"""Cross-platform path, CoreML provider, desktop and packaging regressions."""

import os
import tempfile
import time
import tomllib
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from textbook_scanner import gpu, settings
from textbook_scanner.pipeline import ocr as ocr_pipeline

ROOT = Path(__file__).resolve().parents[1]


class CoreMLProviderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cache = Path(self.tmp.name) / "coreml-cache"
        self.env = patch.dict(
            os.environ,
            {
                "TEXTBOOK_SCANNER_COREML_CACHE_DIR": str(self.cache),
                "TEXTBOOK_SCANNER_COREML_COMPUTE_UNITS": "ALL",
            },
        )
        self.env.start()
        gpu._RUNTIME_CPU_FALLBACK = None
        gpu.available_onnx_providers.cache_clear()
        gpu.apple_gpu_name.cache_clear()

    def tearDown(self):
        gpu._RUNTIME_CPU_FALLBACK = None
        gpu.available_onnx_providers.cache_clear()
        gpu.apple_gpu_name.cache_clear()
        gpu.nvidia_gpu_name.cache_clear()
        self.env.stop()
        self.tmp.cleanup()

    def test_coreml_is_selected_on_macos_and_cpu_fallback_is_kept(self):
        available = ("CoreMLExecutionProvider", "CPUExecutionProvider")
        with (
            patch.object(gpu.sys, "platform", "darwin"),
            patch.object(gpu, "available_onnx_providers", return_value=available),
            patch.object(gpu, "_cuda_runtime_usable", return_value=False),
        ):
            self.assertEqual(
                gpu.onnx_providers(),
                ["CoreMLExecutionProvider", "CPUExecutionProvider"],
            )
            self.assertTrue(gpu.is_gpu_onnx_active())
            args = gpu.onnx_provider_args()
            self.assertEqual(args[1], "CPUExecutionProvider")
            name, options = args[0]
            self.assertEqual(name, "CoreMLExecutionProvider")
            self.assertEqual(options["ModelFormat"], "MLProgram")
            self.assertEqual(options["MLComputeUnits"], "ALL")
            self.assertEqual(options["RequireStaticInputShapes"], "0")
            self.assertEqual(options["EnableOnSubgraphs"], "0")
            self.assertEqual(options["SpecializationStrategy"], "FastPrediction")
            self.assertEqual(options["AllowLowPrecisionAccumulationOnGPU"], "0")
            self.assertEqual(options["ModelCacheDirectory"], str(self.cache))
            self.assertTrue(self.cache.is_dir())

    def test_coreml_is_ignored_off_macos_even_if_provider_is_listed(self):
        available = ("CoreMLExecutionProvider", "CPUExecutionProvider")
        with (
            patch.object(gpu.sys, "platform", "win32"),
            patch.object(gpu, "available_onnx_providers", return_value=available),
            patch.object(gpu, "_cuda_runtime_usable", return_value=False),
        ):
            self.assertEqual(gpu.onnx_providers(), ["CPUExecutionProvider"])
            self.assertEqual(gpu.onnx_provider_args(), ["CPUExecutionProvider"])

    def test_force_cpu_disables_coreml(self):
        available = ("CoreMLExecutionProvider", "CPUExecutionProvider")
        with (
            patch.object(gpu.sys, "platform", "darwin"),
            patch.object(gpu, "available_onnx_providers", return_value=available),
            patch.object(gpu, "_cuda_runtime_usable", return_value=False),
            patch.dict(os.environ, {"TEXTBOOK_SCANNER_FORCE_CPU": "1"}),
        ):
            self.assertEqual(gpu.onnx_providers(), ["CPUExecutionProvider"])
            self.assertEqual(gpu.onnx_provider_args(), ["CPUExecutionProvider"])

    def test_coreml_compute_units_override_is_validated(self):
        with patch.dict(
            os.environ, {"TEXTBOOK_SCANNER_COREML_COMPUTE_UNITS": "all"}
        ):
            self.assertEqual(gpu.coreml_compute_units(), "ALL")
        with patch.dict(
            os.environ, {"TEXTBOOK_SCANNER_COREML_COMPUTE_UNITS": "cpuandgpu"}
        ):
            self.assertEqual(gpu.coreml_compute_units(), "CPUAndGPU")
        with patch.dict(
            os.environ, {"TEXTBOOK_SCANNER_COREML_COMPUTE_UNITS": "nonsense"}
        ):
            self.assertEqual(gpu.coreml_compute_units(), "CPUAndGPU")
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("TEXTBOOK_SCANNER_COREML_COMPUTE_UNITS", None)
            self.assertEqual(gpu.coreml_compute_units(), "CPUAndGPU")

    def test_coreml_session_init_failure_falls_back_to_cpu(self):
        calls = []

        def fake_session(path, sess_options=None, providers=None):
            calls.append(providers)
            if providers and isinstance(providers[0], tuple):
                raise RuntimeError("CoreML init failed")
            return {"providers": providers}

        available = ("CoreMLExecutionProvider", "CPUExecutionProvider")
        with (
            patch.object(gpu.sys, "platform", "darwin"),
            patch.object(gpu, "available_onnx_providers", return_value=available),
            patch.object(gpu, "_cuda_runtime_usable", return_value=False),
            patch.object(gpu, "apple_gpu_name", return_value="Apple M3 Pro"),
            patch.object(gpu, "_MODEL_CPU_FALLBACK", {}),
            patch("onnxruntime.InferenceSession", side_effect=fake_session),
        ):
            session = gpu.create_inference_session("model.onnx")
            self.assertEqual(session["providers"], ["CPUExecutionProvider"])
            self.assertEqual(calls[0][0][0], "CoreMLExecutionProvider")
            self.assertEqual(calls[1], ["CPUExecutionProvider"])
            # Per-model fallback keeps GPU acceleration for other models.
            self.assertEqual(
                gpu.onnx_providers(),
                ["CoreMLExecutionProvider", "CPUExecutionProvider"],
            )
            summary = gpu.acceleration_summary()
            self.assertTrue(summary["gpu_active"])
            self.assertIn("CPU fallback for", str(summary["detail"]))
            self.assertIn("CoreMLExecutionProvider", str(summary["detail"]))
            self.assertIn("model.onnx", summary["cpu_fallbacks"])

    def test_rapidocr_coreml_parameters_and_summary(self):
        available = ("CoreMLExecutionProvider", "CPUExecutionProvider")
        with (
            patch.object(gpu.sys, "platform", "darwin"),
            patch.object(gpu, "available_onnx_providers", return_value=available),
            patch.object(gpu, "_cuda_runtime_usable", return_value=False),
            patch.object(gpu, "apple_gpu_name", return_value="Apple M2"),
            patch.dict(
                os.environ, {"TEXTBOOK_SCANNER_COREML_COMPUTE_UNITS": "CPUAndGPU"}
            ),
        ):
            params = gpu.rapidocr_provider_params()
            self.assertIs(params["EngineConfig.onnxruntime.use_coreml"], True)
            self.assertEqual(
                params["EngineConfig.onnxruntime.coreml_ep_cfg.ModelFormat"],
                "MLProgram",
            )
            self.assertEqual(
                params["EngineConfig.onnxruntime.coreml_ep_cfg.MLComputeUnits"],
                "CPUAndGPU",
            )
            self.assertEqual(
                params["EngineConfig.onnxruntime.coreml_ep_cfg.SpecializationStrategy"],
                "FastPrediction",
            )
            self.assertEqual(
                params["EngineConfig.onnxruntime.coreml_ep_cfg.ModelCacheDirectory"],
                str(self.cache),
            )
            summary = gpu.acceleration_summary()
            self.assertEqual(summary["active_provider"], "CoreMLExecutionProvider")
            self.assertTrue(summary["gpu_active"])
            self.assertEqual(summary["apple_gpu"], "Apple M2")
            self.assertIn("CoreML", str(summary["detail"]))
            self.assertIn("Apple M2", str(summary["detail"]))

    def test_coreml_compile_lock_serializes_and_is_reentrant(self):
        import sys as _sys
        import tempfile
        from types import SimpleNamespace

        calls = []
        fake_fcntl = SimpleNamespace(
            LOCK_EX=2,
            LOCK_UN=8,
            flock=lambda fd, operation: calls.append(operation),
        )
        with (
            tempfile.TemporaryDirectory() as cache_tmp,
            patch.dict(
                os.environ, {"TEXTBOOK_SCANNER_COREML_CACHE_DIR": ""}
            ),
            patch.object(gpu.sys, "platform", "darwin"),
            patch.object(gpu, "_coreml_available", return_value=True),
            patch.object(gpu, "force_cpu_requested", return_value=False),
            patch.dict(_sys.modules, {"fcntl": fake_fcntl}),
            patch.object(settings, "DATA_DIR", Path(cache_tmp)),
        ):
            cache = Path(cache_tmp) / "ml-cache" / "coreml"
            stale = cache / "111" / "0_dynamic_mlprogram" / "model"
            stale.mkdir(parents=True)
            (stale / "weights.bin").write_bytes(b"partial")
            valid = cache / "222" / "0_dynamic_mlprogram" / "model"
            valid.mkdir(parents=True)
            (valid / "Manifest.json").write_text("{}", encoding="utf-8")
            with gpu.coreml_compile_lock():
                with gpu.coreml_compile_lock():
                    pass
            self.assertEqual(calls, [2, 8])
            self.assertFalse(stale.exists())
            self.assertTrue(valid.is_dir())
            with gpu.coreml_compile_lock():
                pass
            self.assertEqual(calls, [2, 8, 2, 8])
            self.assertTrue(
                (Path(cache_tmp) / "ml-cache" / "coreml-compile.lock").is_file()
            )
        calls.clear()
        with patch.object(gpu.sys, "platform", "win32"):
            with gpu.coreml_compile_lock():
                pass
        self.assertEqual(calls, [])

    def test_load_rapidocr_models_is_optional_for_fakes(self):
        from types import SimpleNamespace

        class FakeEngine:
            def __init__(self):
                self.loaded = []

            def _load_det_model(self):
                self.loaded.append("det")

            def _load_rec_model(self):
                self.loaded.append("rec")

        engine = FakeEngine()
        gpu.load_rapidocr_models(engine)
        self.assertEqual(engine.loaded, ["det", "rec"])
        gpu.load_rapidocr_models(SimpleNamespace())

    def test_apple_gpu_name_uses_sysctl_on_macos(self):
        result = Mock(returncode=0, stdout="Apple M4 Pro\n")
        with (
            patch.object(gpu.sys, "platform", "darwin"),
            patch.object(gpu.subprocess, "run", return_value=result) as run,
        ):
            self.assertEqual(gpu.apple_gpu_name(), "Apple M4 Pro")
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0][:2], ["sysctl", "-n"])
        gpu.apple_gpu_name.cache_clear()
        with patch.object(gpu.sys, "platform", "win32"):
            self.assertIsNone(gpu.apple_gpu_name())


class OrientationExecutorTests(unittest.TestCase):
    def test_orientation_executor_uses_processes_on_macos_and_windows(self):
        from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
        from types import SimpleNamespace

        from textbook_scanner.pipeline import import_images as import_mod

        for platform in ("darwin", "win32"):
            with patch.object(import_mod, "sys", SimpleNamespace(platform=platform)):
                pool = import_mod._orientation_executor(3)
                try:
                    self.assertIsInstance(pool, ProcessPoolExecutor)
                finally:
                    pool.shutdown(wait=True)
                single = import_mod._orientation_executor(1)
                try:
                    self.assertIsInstance(single, ThreadPoolExecutor)
                finally:
                    single.shutdown(wait=True)
        with patch.object(import_mod, "sys", SimpleNamespace(platform="linux")):
            pool = import_mod._orientation_executor(3)
            try:
                self.assertIsInstance(pool, ThreadPoolExecutor)
            finally:
                pool.shutdown(wait=True)

    def test_orientation_worker_plan_windows_vram_and_batch_gates(self):
        from textbook_scanner.pipeline.import_images import orientation_worker_plan

        # macOS keeps its existing three-process CoreML pool.
        self.assertEqual(orientation_worker_plan(22, 16, platform="darwin"), (3, True))
        self.assertEqual(orientation_worker_plan(2, 16, platform="darwin"), (2, True))
        self.assertEqual(orientation_worker_plan(10, 1, platform="darwin"), (1, False))
        # Windows uses processes only for larger batches with enough VRAM.
        self.assertEqual(
            orientation_worker_plan(22, 16, platform="win32", vram_mb=24564),
            (4, True),
        )
        self.assertEqual(
            orientation_worker_plan(22, 16, platform="win32", vram_mb=8192),
            (4, True),
        )
        self.assertEqual(
            orientation_worker_plan(22, 16, platform="win32", vram_mb=6144),
            (2, True),
        )
        self.assertEqual(
            orientation_worker_plan(22, 16, platform="win32", vram_mb=4096),
            (4, False),
        )
        self.assertEqual(
            orientation_worker_plan(22, 16, platform="win32", vram_mb=None),
            (4, False),
        )
        self.assertEqual(
            orientation_worker_plan(5, 16, platform="win32", vram_mb=24564),
            (4, False),
        )
        self.assertEqual(
            orientation_worker_plan(22, 16, platform="linux"),
            (4, False),
        )

    def test_dedicated_gpu_memory_is_none_off_windows(self):
        from textbook_scanner import gpu

        with patch.object(gpu.sys, "platform", "linux"):
            self.assertIsNone(gpu.dedicated_gpu_memory_mb())


class PlatformSettingsTests(unittest.TestCase):
    def test_platform_user_data_dirs(self):
        home = Path("/home/tester")
        self.assertEqual(
            settings._platform_user_data_dir(
                "win32", {"LOCALAPPDATA": "/win/local"}, home
            ),
            Path("/win/local") / "Textbook Scanner",
        )
        self.assertEqual(
            settings._platform_user_data_dir("darwin", {}, home),
            home / "Library" / "Application Support" / "Textbook Scanner",
        )
        self.assertEqual(
            settings._platform_user_data_dir(
                "linux", {"XDG_DATA_HOME": "/xdg/data"}, home
            ),
            Path("/xdg/data") / "textbook-scanner",
        )
        self.assertEqual(
            settings._platform_user_data_dir("linux", {}, home),
            home / ".local" / "share" / "textbook-scanner",
        )

    def test_frozen_darwin_always_uses_application_support(self):
        with (
            patch.object(settings.sys, "platform", "darwin"),
            patch.object(settings, "_is_writable_dir", return_value=True) as writable,
        ):
            chosen = settings._frozen_app_root()
            expected = (
                Path.home() / "Library" / "Application Support" / "Textbook Scanner"
            )
            self.assertEqual(chosen, expected)
            writable.assert_not_called()

    def test_frozen_linux_prefers_writable_install_then_xdg(self):
        exe = Path("/opt/TextbookScanner/textbook-scanner")
        with (
            patch.object(settings.sys, "platform", "linux"),
            patch.object(settings, "_is_writable_dir", return_value=True),
            patch.object(settings.sys, "executable", str(exe)),
        ):
            self.assertEqual(settings._frozen_app_root(), exe.resolve().parent)
        with tempfile.TemporaryDirectory() as tmp:
            with (
                patch.object(settings.sys, "platform", "linux"),
                patch.object(settings, "_is_writable_dir", return_value=False),
                patch.object(settings.sys, "executable", "/usr/bin/textbook-scanner"),
                patch.dict(os.environ, {"XDG_DATA_HOME": tmp}),
            ):
                self.assertEqual(
                    settings._frozen_app_root(), Path(tmp) / "textbook-scanner"
                )

    def test_tesseract_candidates_are_platform_specific_in_module(self):
        if os.name == "nt":
            self.assertTrue(
                any(
                    "Tesseract-OCR" in str(path)
                    for path in settings.TESSERACT_CANDIDATES
                )
            )
        elif settings.sys.platform == "darwin":
            self.assertTrue(
                any(
                    "/opt/homebrew/bin" in str(p) or "/usr/local/bin" in str(p)
                    for p in settings.TESSERACT_CANDIDATES
                )
            )
        else:
            self.assertTrue(
                any("/usr/bin" in str(p) for p in settings.TESSERACT_CANDIDATES)
            )

    def test_ensure_tessdata_copies_from_discovered_system_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "system-tessdata"
            (source / "configs").mkdir(parents=True)
            (source / "tessconfigs").mkdir(parents=True)
            for name in (
                "deu.traineddata",
                "eng.traineddata",
                "osd.traineddata",
                "pdf.ttf",
            ):
                (source / name).write_bytes(b"x")
            (source / "configs" / "pdf").write_text("config", encoding="utf-8")
            destination = root / "app-tessdata"
            destination.mkdir()
            (destination / "deu.traineddata").write_bytes(b"pinned")
            with (
                patch.object(settings, "TESSDATA_DIR", destination),
                patch.object(
                    settings,
                    "tesseract_system_tessdata_dirs",
                    return_value=[source],
                ),
            ):
                ocr_pipeline._ensure_tessdata()
            # Existing pinned data is never overwritten; missing extras are copied.
            self.assertEqual((destination / "deu.traineddata").read_bytes(), b"pinned")
            self.assertTrue((destination / "pdf.ttf").is_file())
            self.assertTrue((destination / "eng.traineddata").is_file())
            self.assertTrue((destination / "configs" / "pdf").is_file())
            self.assertTrue((destination / "tessconfigs").is_dir())


class DesktopCrossPlatformTests(unittest.TestCase):
    def test_app_icon_assets_exist_for_every_platform(self):
        import desktop

        for platform, filename in (
            ("win32", "TextbookScanner.ico"),
            ("darwin", "TextbookScanner.icns"),
            ("linux", "TextbookScanner.png"),
        ):
            with patch.object(desktop.sys, "platform", platform):
                icon = desktop._app_icon_path()
                self.assertIsNotNone(icon)
                self.assertTrue(icon.endswith(filename))
                self.assertTrue(Path(icon).is_file())
        icns = ROOT / "assets" / "TextbookScanner.icns"
        self.assertEqual(icns.read_bytes()[:4], b"icns")

    def test_browser_mode_env_and_fallback(self):
        import desktop

        with patch.dict(os.environ, {"TEXTBOOK_SCANNER_BROWSER": "1"}):
            self.assertTrue(desktop._browser_mode_requested())
        with patch.dict(os.environ, {"TEXTBOOK_SCANNER_BROWSER": ""}):
            self.assertFalse(desktop._browser_mode_requested())

        done = desktop.threading.Event()
        with (
            patch.object(desktop, "_wait_for_server"),
            patch.object(desktop.webbrowser, "open") as open_browser,
            patch.dict(
                os.environ,
                {
                    "TEXTBOOK_SCANNER_AUTOCLOSE": "0.05",
                    "TEXTBOOK_SCANNER_NO_BROWSER": "",
                },
            ),
        ):
            started = time.monotonic()
            desktop._serve_in_browser("http://127.0.0.1:9", done, [])
            self.assertLess(time.monotonic() - started, 2)
            open_browser.assert_called_once_with("http://127.0.0.1:9", new=1)

        with (
            patch.object(desktop, "_wait_for_server"),
            patch.object(desktop.webbrowser, "open") as open_browser,
            patch.dict(
                os.environ,
                {
                    "TEXTBOOK_SCANNER_AUTOCLOSE": "0.05",
                    "TEXTBOOK_SCANNER_NO_BROWSER": "1",
                },
            ),
        ):
            desktop._serve_in_browser("http://127.0.0.1:9", done, [])
            open_browser.assert_not_called()

    def test_confirm_close_allows_close_without_dialog(self):
        import desktop

        with (
            patch.object(desktop.sys, "platform", "linux"),
            patch.object(desktop.shutil, "which", return_value=None),
        ):
            self.assertTrue(desktop._confirm_close())
        with (
            patch.object(desktop.sys, "platform", "linux"),
            patch.object(desktop.shutil, "which", return_value="/usr/bin/zenity"),
            patch.object(
                desktop.subprocess, "run", return_value=Mock(returncode=1)
            ) as run,
        ):
            self.assertFalse(desktop._confirm_close())
            self.assertEqual(run.call_args.args[0][0], "zenity")


class PackagingCrossPlatformTests(unittest.TestCase):
    def test_macos_and_linux_specs_and_scripts_exist(self):
        mac_spec = (ROOT / "TextbookScannerMac.spec").read_text(encoding="utf-8")
        self.assertIn("BUNDLE(", mac_spec)
        self.assertIn("TextbookScanner.icns", mac_spec)
        self.assertIn("LSMinimumSystemVersion", mac_spec)
        self.assertIn("NSLocalNetworkUsageDescription", mac_spec)
        linux_spec = (ROOT / "TextbookScannerLinux.spec").read_text(encoding="utf-8")
        self.assertIn("COLLECT(", linux_spec)
        self.assertIn('name="textbook-scanner"', linux_spec)
        for script in (
            "scripts/setup_macos.sh",
            "scripts/setup_linux.sh",
            "scripts/build_macos.sh",
            "scripts/make_macos_dmg.sh",
            "scripts/build_linux.sh",
            "scripts/install_linux.sh",
            "start.sh",
        ):
            path = ROOT / script
            self.assertTrue(path.is_file(), script)
            self.assertTrue(
                path.read_text(encoding="utf-8").startswith("#!/usr/bin/env bash")
            )

    def test_bundle_inputs_collect_platform_webview_only_where_available(self):
        source = (ROOT / "scripts/bundle_inputs.py").read_text(encoding="utf-8")
        self.assertIn('if sys.platform == "win32"', source)
        self.assertIn('elif sys.platform == "darwin"', source)
        self.assertIn("webview.platforms.cocoa", source)
        self.assertIn("webview.platforms.gtk", source)
        self.assertIn("PySide6.QtWebEngineWidgets", source)
        self.assertIn("TextbookScanner.icns", source)
        self.assertIn("TextbookScanner.png", source)

    def test_linux_native_extra_and_frozen_sandbox_setting(self):
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
            "project"
        ]
        extra = project["optional-dependencies"]["linux-native"]
        self.assertTrue(any("pywebview[pyside6]" in item for item in extra))
        self.assertTrue(any("sys_platform == 'linux'" in item for item in extra))
        desktop_source = (ROOT / "desktop.py").read_text(encoding="utf-8")
        self.assertIn("QTWEBENGINE_DISABLE_SANDBOX", desktop_source)
        self.assertIn('background_color="#0a0d12"', desktop_source)
        start = (ROOT / "start.sh").read_text(encoding="utf-8")
        self.assertIn("--extra linux-native", start)

    def test_workflow_runs_tests_on_apple_silicon_and_linux(self):
        workflow = (ROOT / ".github/workflows/regression.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("ubuntu-latest", workflow)
        self.assertIn("macos-15", workflow)

    def test_macos_packaging_is_arm64_only(self):
        self.assertFalse((ROOT / "scripts" / "build_macos_intel.sh").exists())
        self.assertFalse((ROOT / "packaging" / "macos-intel").exists())
        self.assertFalse((ROOT / "scripts" / "make_macos_universal_dmg.sh").exists())
        self.assertTrue((ROOT / "scripts" / "make_macos_dmg.sh").is_file())
        build = (ROOT / "scripts" / "build_macos.sh").read_text(encoding="utf-8")
        self.assertIn('if [[ "$ARCH" != "arm64" ]]; then', build)
        self.assertIn("-macOS-arm64.zip", build)
        self.assertNotIn("Warning: official macOS builds", build)
        setup = (ROOT / "scripts" / "setup_macos.sh").read_text(encoding="utf-8")
        self.assertIn('if [[ "$(uname -m)" != "arm64" ]]; then', setup)
        self.assertIn("exit 1", setup)
        spec = (ROOT / "TextbookScannerMac.spec").read_text(encoding="utf-8")
        self.assertIn('target_arch="arm64"', spec)
        workflow = (ROOT / ".github" / "workflows" / "release-unix.yml").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("macos-15-intel", workflow)
        self.assertNotIn("macos-intel", workflow)
        self.assertNotIn("x86_64.zip", workflow)
        self.assertNotIn("universal.dmg", workflow)
        self.assertIn("make_macos_dmg.sh", workflow)
        self.assertIn("TextbookScanner-${VERSION}-macos-arm64.dmg", workflow)
        self.assertIn("SHA256SUMS-macos-arm64.txt", workflow)
        gpu_source = (ROOT / "src" / "textbook_scanner" / "gpu.py").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("platform.machine", gpu_source)


if __name__ == "__main__":
    unittest.main()
