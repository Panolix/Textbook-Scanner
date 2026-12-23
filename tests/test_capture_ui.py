"""Tests for optional Fujifilm tether capture routes and UI."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from textbook_scanner import settings
from textbook_scanner.main import app
from textbook_scanner.routes import camera as camera_routes


def _isolate_settings(root: Path):
    return patch.multiple(
        settings,
        APP_ROOT=root,
        DATA_DIR=root / "data",
        PROJECTS_DIR=root / "projects",
        DB_PATH=root / "data/app.db",
        LOG_DIR=root / "data/logs",
    )


class CaptureUITests(unittest.TestCase):
    def test_capture_page_and_status_with_tether_available(self):
        with tempfile.TemporaryDirectory() as tmp:
            with _isolate_settings(Path(tmp)):
                with TestClient(app) as client:
                    res = client.get("/capture")
                    self.assertEqual(res.status_code, 200)
                    self.assertIn("Camera Capture", res.text)

                    st = client.get("/api/capture/status")
                    self.assertEqual(st.status_code, 200)
                    data = st.json()
                    self.assertTrue(data["tether_available"])
                    self.assertFalse(data["streaming"])
                    self.assertIn("Create new book", res.text)
                    self.assertIn("Add to existing book", res.text)

    def test_capture_new_book_and_existing_book_modes(self):
        with tempfile.TemporaryDirectory() as tmp:
            with _isolate_settings(Path(tmp)):
                with TestClient(app) as client:
                    # Empty library: Add to existing book is present but disabled.
                    empty_res = client.get("/capture")
                    self.assertEqual(empty_res.status_code, 200)
                    self.assertIn('id="btn-mode-new"', empty_res.text)
                    self.assertIn('id="btn-mode-existing"', empty_res.text)
                    self.assertIn("Your library has no books yet", empty_res.text)

                    # Creating a book with split_spreads=1 preserves spread mode.
                    created = client.post(
                        "/capture/new-book",
                        data={
                            "title": "Algebra",
                            "source_dir": "",
                            "split_spreads": "1",
                        },
                        follow_redirects=False,
                    )
                    self.assertEqual(created.status_code, 303)
                    self.assertIn("/capture?project=1", created.headers["location"])

                    # With a book in library, /capture offers choosing it in Add to existing book.
                    with_books = client.get("/capture")
                    self.assertEqual(with_books.status_code, 200)
                    self.assertIn('id="cap-project-pick"', with_books.text)
                    self.assertIn("Algebra", with_books.text)
                    self.assertNotIn("Your library has no books yet", with_books.text)

                    # Selected project preserves split_spreads=1 and offers Change book.
                    selected = client.get("/capture?project=1")
                    self.assertEqual(selected.status_code, 200)
                    self.assertIn("Change book", selected.text)
                    # Live single-page vs spread detection is automatic; the
                    # old manual Spread mode checkbox is gone, while new
                    # camera books still default their processing split to on.
                    self.assertNotIn('id="chk-spreads"', selected.text)
                    self.assertNotIn("Spread mode", selected.text)

    def test_capture_new_book_split_spreads_parsing(self):
        from textbook_scanner import db

        with tempfile.TemporaryDirectory() as tmp:
            with _isolate_settings(Path(tmp)):
                with TestClient(app) as client:
                    for title, raw in [
                        ("Single", ""),
                        ("UpperFalse", "False"),
                        ("UpperOff", " OFF "),
                        ("Flat", "0"),
                        ("Spread", "1"),
                    ]:
                        res = client.post(
                            "/capture/new-book",
                            data={
                                "title": title,
                                "source_dir": "",
                                "split_spreads": raw,
                            },
                            follow_redirects=False,
                        )
                        self.assertEqual(res.status_code, 303)
                    by_title = {p["title"]: p for p in db.list_projects()}
                    self.assertEqual(by_title["Single"]["split_spreads"], 0)
                    self.assertEqual(by_title["UpperFalse"]["split_spreads"], 0)
                    self.assertEqual(by_title["UpperOff"]["split_spreads"], 0)
                    self.assertEqual(by_title["Flat"]["split_spreads"], 0)
                    self.assertEqual(by_title["Spread"]["split_spreads"], 1)

    def test_capture_page_lists_fast_raw_transports(self):
        with tempfile.TemporaryDirectory() as tmp:
            with _isolate_settings(Path(tmp)):
                with TestClient(app) as client:
                    res = client.get("/capture")
                    self.assertEqual(res.status_code, 200)
                    html = res.text
                    for option in (
                        'value="auto|auto"',
                        'value="hdmi|auto"',
                        'value="usb_only|usb_raw"',
                        'value="usb_only|wifi_raw"',
                    ):
                        self.assertIn(option, html)
                    self.assertIn("wifi_raw_ip", html)
                    self.assertIn('class="capture-toggle"', html)
                    self.assertIn('id="chk-manual"', html)
                    self.assertIn('id="chk-enabled"', html)
                    self.assertIn('id="chk-auto"', html)
                    self.assertNotIn("Fast raw PTP connects without", html)
                    self.assertNotIn("(SDK)", html)
                    self.assertNotIn('|usb"', html)
                    self.assertNotIn('|wifi_local"', html)
                    self.assertNotIn('|wifi_ip"', html)
                    self.assertNotIn('<option value="raw">', html)
                    self.assertIn('<option value="both">', html)

    def test_capture_page_count_uses_decodable_stems_not_raw_sidecars(self):
        with tempfile.TemporaryDirectory() as tmp:
            cam = Path(tmp)
            (cam / "page_0001.JPG").write_bytes(b"jpg")
            (cam / "page_0001.RAF").write_bytes(b"raf")
            (cam / "DSCF0002.jpg").write_bytes(b"jpg")
            (cam / "notes.txt").write_text("ignore", encoding="utf-8")
            self.assertEqual(camera_routes._count_pages(str(cam)), 2)
            raw_only = cam / "raw_only"
            raw_only.mkdir()
            (raw_only / "DSCF0003.RAF").write_bytes(b"raf")
            self.assertEqual(camera_routes._count_pages(str(raw_only)), 0)

    def test_bundled_tesseract_configs_are_tracked_for_release_builds(self):
        root = Path(__file__).resolve().parents[1]
        for rel in (
            "packaging/tessdata/configs/hocr",
            "packaging/tessdata/tessconfigs/batch",
            "packaging/tessdata/pdf.ttf",
        ):
            self.assertTrue((root / rel).is_file(), rel)
        source = (root / "scripts/bundle_inputs.py").read_text(encoding="utf-8")
        self.assertIn('root / "packaging/tessdata" / name', source)
        self.assertIn("Missing pinned Tesseract asset", source)

    def test_capture_config_persists_split_mode_and_snap_marks_needs_import(self):
        from textbook_scanner import db

        calls = []

        class FakeManager:
            def status(self):
                return {"active": False, "streaming": False}

            def configure_analysis(self, **kwargs):
                calls.append(("analysis", dict(kwargs)))

            def set_capture_format(self, fmt):
                calls.append(("format", fmt))
                return fmt

            def start_streaming(self, **kwargs):
                calls.append(("start", dict(kwargs)))
                return {"streaming": True}

            def capture_to(self, path, *, allow_implicit_recovery, destination_id):
                if allow_implicit_recovery:
                    raise AssertionError("Snap must only request a new shot")
                calls.append(("capture", path))
                return {"files": ["page_0001.JPG"], "elapsed": 1.0}

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cam = root / "cam"
            cam.mkdir()
            (cam / "page_0001.JPG").write_bytes(b"\xff\xd8\xff\xd9")
            (cam / "page_0001.RAF").write_bytes(b"raw")
            with (
                _isolate_settings(root),
                patch.object(
                    camera_routes, "_get_manager", return_value=(FakeManager(), RuntimeError)
                ),
            ):
                db.init_db()
                pid = db.create_project("Capture book", "", str(cam), page_size="auto")
                db.update_project(pid, split_spreads=1)
                with TestClient(app) as client:
                    res = client.post(
                        "/api/capture/config",
                        json={
                            "project_id": pid,
                            "capture_format": "jpg",
                            "split_spreads": False,
                        },
                    )
                    self.assertEqual(res.status_code, 200)
                    self.assertEqual(db.get_project(pid)["split_spreads"], 0)
                    analysis_calls = [c[1] for c in calls if c[0] == "analysis"]
                    self.assertFalse(analysis_calls[-1]["split_spreads"])
                    # Omitting split_spreads on Start uses the project's saved mode.
                    calls.clear()
                    res = client.post(
                        "/api/capture/start",
                        json={"project_id": pid, "source": "usb_only"},
                    )
                    self.assertEqual(res.status_code, 200)
                    analysis_calls = [c[1] for c in calls if c[0] == "analysis"]
                    start_calls = [c[1] for c in calls if c[0] == "start"]
                    self.assertFalse(analysis_calls[-1]["split_spreads"])
                    self.assertFalse(start_calls[-1]["split_spreads"])
                    # A successful capture marks the book for re-import.
                    db.update_project(pid, status="done")
                    res = client.post("/api/capture/snap", json={"project_id": pid})
                    self.assertEqual(res.status_code, 200)
                    self.assertEqual(res.json()["folder_pages"], 1)
                    self.assertEqual(db.get_project(pid)["status"], "needs_import")

    def test_replay_recovery_is_bound_to_original_book_and_exposure(self):
        from fuji_tether import CameraError, CameraManager
        from PIL import Image

        from textbook_scanner import db

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            frames = root / "frames"
            frames.mkdir()
            Image.new("RGB", (160, 110), "white").save(frames / "frame.jpg")
            env = {
                "FUJI_TETHER_CAMERA_BACKEND": "replay",
                "FUJI_TETHER_REPLAY_DIR": str(frames),
                "FUJI_TETHER_REPLAY_FAULTS": '[{"type":"capture_lost","capture":1},{"type":"capture_lost","capture":2}]',
            }
            with _isolate_settings(root), patch.dict(os.environ, env), TestClient(app) as client:
                mgr = CameraManager(liveview_source="usb_only")
                self.addCleanup(mgr.shutdown)
                with patch.object(camera_routes, "_get_manager", return_value=(mgr, CameraError)):
                    ids = []
                    for name in ("First", "Second"):
                        (root / name).mkdir()
                        pid = db.create_project(name, "", str(root / name), page_size="auto")
                        db.update_project(pid, status="done")
                        ids.append(pid)
                    first, second = ids
                    api = "/api/capture/"
                    book = {"project_id": first}
                    start = client.post(api + "start", json={**book, "source": "usb_only", "manual_focus": True, "enabled": False})
                    self.assertEqual(start.status_code, 200, start.text)
                    self.assertEqual(client.post(api + "snap", json=book).status_code, 400)
                    state = client.get(api + "status", params=book).json()
                    self.assertTrue(state["can_recover"])
                    cid = state["capture_uncertain"]["capture_id"]
                    wrong = {"project_id": second, "capture_id": cid}
                    self.assertFalse(client.get(api + "status", params={"project_id": second}).json()["can_recover"])
                    for action in ("snap", "recover"):
                        self.assertEqual(client.post(api + action, json=wrong).status_code, 409)
                    db.update_project(second, source_dir=str(root / "First"))
                    self.assertEqual(client.post(api + "recover", json=wrong).status_code, 409)
                    request = {**book, "capture_id": cid}
                    result = client.post(api + "recover", json=request)
                    self.assertEqual(result.status_code, 200, result.text)
                    self.assertTrue(result.json()["recovered"])
                    self.assertEqual(result.json()["folder_pages"], 1)
                    self.assertEqual(db.get_project(first)["status"], "needs_import")
                    self.assertEqual(db.get_project(second)["status"], "done")
                    self.assertEqual(list((root / "Second").iterdir()), [])
                    self.assertEqual(client.post(api + "recover", json=request).status_code, 409)
                    self.assertEqual(client.post(api + "snap", json=book).status_code, 400)
                    ack = api + "acknowledge"
                    self.assertEqual(client.post(ack, json={**request, "acknowledge": True}).status_code, 409)
                    current = {"capture_id": mgr.status()["capture_uncertain"]["capture_id"]}
                    self.assertEqual(client.post(ack, json=current).status_code, 400)
                    self.assertEqual(client.post(ack, json={**current, "acknowledge": True}).status_code, 200)
                    self.assertIsNone(mgr.status()["capture_uncertain"])
                    self.assertFalse(mgr.status()["auto_capture"])
                    mgr.shutdown()

    def test_bundled_fuji_tether_wheel_includes_windows_raw_usb(self):
        import zipfile

        root = Path(__file__).resolve().parents[1]
        wheels = sorted((root / "packaging" / "tether").glob("fuji_tether-*.whl"))
        self.assertEqual(len(wheels), 1)
        with zipfile.ZipFile(wheels[0]) as zf:
            names = set(zf.namelist())
            profiles_src = zf.read(
                "fuji_tether/detection/document/profiles.py"
            ).decode("utf-8")
            registry_src = zf.read(
                "fuji_tether/detection/registry.py"
            ).decode("utf-8")
        self.assertIn("fuji_tether/wpd_usb.py", names)
        self.assertIn("fuji_tether/raw_usb.py", names)
        self.assertIn("fuji_tether/raw_usb_worker.py", names)
        self.assertIn("fuji_tether/raw_ptp.py", names)
        self.assertIn("fuji_tether/detection/__init__.py", names)
        self.assertIn("fuji_tether/detection/api.py", names)
        self.assertIn("fuji_tether/detection/document/analysis.py", names)
        self.assertIn("fuji_tether/detection/document/report.py", names)
        self.assertIn("fuji_tether/detection/film35/analyzer.py", names)
        # v1.0.1+ engine additions: capture safety/ledger/HUD/replay + dashboard asset.
        self.assertIn("fuji_tether/session_ledger.py", names)
        self.assertIn("fuji_tether/exposure_status.py", names)
        self.assertIn("fuji_tether/replay_backend.py", names)
        self.assertIn("fuji_tether/raw_probe.py", names)
        self.assertIn("fuji_tether/flat_field.py", names)
        self.assertIn("fuji_tether/dashboard.html", names)
        self.assertNotIn("fuji_tether/sdk_macos.py", names)
        self.assertNotIn("fuji_tether/sdk_worker.py", names)
        # The old separate single-page profile is gone; book auto-detects both
        # spreads and single pages and legacy ids resolve to book.
        self.assertNotIn('id="single_page"', profiles_src)
        self.assertIn("recognises two-page spreads", profiles_src)
        self.assertIn('"single_page": "book"', registry_src)
        self.assertIn('"single": "book"', registry_src)
        import fuji_tether

        version = tuple(int(part) for part in fuji_tether.__version__.split(".")[:3])
        self.assertGreaterEqual(version, (1, 0, 2))

    def test_frozen_bundled_fuji_tether_models_resolve_from_meipass(self):
        from textbook_scanner import settings

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            meipass = root / "_MEI"
            (meipass / "models").mkdir(parents=True)
            self.assertEqual(
                settings._bundled_fuji_tether_dir(meipass, root / "data"),
                meipass / "models",
            )
            self.assertEqual(
                settings._bundled_fuji_tether_dir(root / "no_mei", root / "data"),
                root / "data" / "fuji_tether",
            )
            self.assertEqual(
                settings._bundled_fuji_tether_dir(None, root / "data"),
                root / "data" / "fuji_tether",
            )

    def test_capture_tab_pins_and_bundles_fuji_tether_models(self):
        import os

        from textbook_scanner import settings
        from textbook_scanner.models import manifest, model_path

        entries = [e for e in manifest()["files"] if e["folder"] == "fuji_tether"]
        self.assertEqual(
            {e["name"] for e in entries},
            {
                "palm_detection_mediapipe_2023feb.onnx",
                "handpose_estimation_mediapipe_2023feb.onnx",
                "docquadnet256-entropia-v4.onnx",
            },
        )
        for entry in entries:
            self.assertEqual(len(entry["sha256"]), 64)
            self.assertTrue(entry["url"].startswith("https://"))
            self.assertEqual(
                model_path("fuji_tether", entry["name"]),
                settings.FUJI_TETHER_DIR / entry["name"],
            )
        bundle_inputs = (
            Path(__file__).resolve().parents[1] / "scripts/bundle_inputs.py"
        ).read_text(encoding="utf-8")
        self.assertIn('"models" if model["folder"] == "fuji_tether"', bundle_inputs)
        self.assertIn('collect_all("fuji_tether")', bundle_inputs)
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("FUJI_TETHER_MODELS_DIR", None)
            cls, _err = camera_routes._import_tether()
            self.assertIsNotNone(cls)
            self.assertEqual(
                os.environ.get("FUJI_TETHER_MODELS_DIR"),
                str(settings.FUJI_TETHER_DIR),
            )

    def test_capture_status_uses_generic_overlay_descriptor(self):
        class FakeManager:
            def status(self):
                return {"streaming": True}

            def get_analysis(self):
                return {"found": False, "page": None}

            def get_overlay(self):
                return {
                    "found": False,
                    "ready": False,
                    "empty_hint": "Point the camera at the open book",
                    "checks": [
                        {
                            "id": "gate",
                            "label": "Film gate",
                            "state": "off",
                            "detail": "",
                        }
                    ],
                    "focus": {},
                    "primitives": [],
                }

        with tempfile.TemporaryDirectory() as tmp:
            with (
                _isolate_settings(Path(tmp)),
                patch.object(
                    camera_routes,
                    "_get_manager",
                    return_value=(FakeManager(), RuntimeError),
                ),
            ):
                with TestClient(app) as client:
                    st = client.get("/api/capture/status")
                    self.assertEqual(st.status_code, 200)
                    overlay = st.json()["overlay"]
                    self.assertFalse(overlay["found"])
                    self.assertEqual(overlay["primitives"], [])
                    self.assertEqual(overlay["checks"][0]["label"], "Film gate")

                    page = client.get("/capture")
                    self.assertEqual(page.status_code, 200)
                    html = page.text
                    self.assertIn('id="cap-detect-hint"', html)
                    self.assertIn("data.overlay", html)
                    self.assertIn("overlayVisible", html)
                    self.assertIn("renderChecks", html)
                    self.assertNotIn("analysis.page.quad", html)
                    self.assertNotIn("analysis.page.spine", html)

    def test_capture_start_stops_active_session_before_restart(self):
        calls = []

        class FakeManager:
            def status(self):
                return {"active": True, "streaming": True}

            def stop_streaming(self):
                calls.append("stop")
                return {"streaming": False}

            def configure_sdk_transport(self, *, transport=None, wifi_ip=None):
                calls.append(("transport", transport, wifi_ip))

            def set_capture_format(self, fmt):
                calls.append(("format", fmt))
                return fmt

            def configure_analysis(self, **kwargs):
                calls.append(("analysis", dict(kwargs)))

            def start_streaming(self, **kwargs):
                calls.append(("start", kwargs))
                return {"streaming": True}

        with tempfile.TemporaryDirectory() as tmp:
            with (
                _isolate_settings(Path(tmp)),
                patch.object(
                    camera_routes,
                    "_get_manager",
                    return_value=(FakeManager(), RuntimeError),
                ),
            ):
                with TestClient(app) as client:
                    res = client.post(
                        "/api/capture/start",
                        json={
                            "source": "usb_only",
                            "sdk_transport": "wifi_raw_ip",
                            "wifi_ip": "192.168.2.82",
                            "capture_format": "jpg",
                            "split_spreads": True,
                            "auto_capture": False,
                            "enabled": False,
                            "manual_focus": True,
                        },
                    )
                    self.assertEqual(res.status_code, 200)
        self.assertEqual(calls[0], "stop")
        self.assertIn(("transport", "wifi_raw_ip", "192.168.2.82"), calls)
        analysis_calls = [c[1] for c in calls if c[0] == "analysis"]
        self.assertEqual(analysis_calls[-1].get("manual_focus"), True)
        self.assertEqual(analysis_calls[-1].get("enabled"), False)
        self.assertEqual(calls[-1][0], "start")
        self.assertLess(calls.index("stop"), calls.index(calls[-1]))

    def test_capture_frame_uses_sequence_waits_and_returns_204_when_idle(self):
        class FakeManager:
            def __init__(self):
                self.wait_calls = []
                self.reply = (None, 5)

            def get_frame(self):
                return (b"old", 5)

            def wait_for_frame(self, after_seq, timeout=0.25):
                self.wait_calls.append((after_seq, timeout))
                return self.reply

        mgr = FakeManager()
        with tempfile.TemporaryDirectory() as tmp:
            with (
                _isolate_settings(Path(tmp)),
                patch.object(
                    camera_routes, "_get_manager", return_value=(mgr, RuntimeError)
                ),
            ):
                with TestClient(app) as client:
                    res = client.get("/api/capture/frame.jpg?after_seq=5")
                    self.assertEqual(res.status_code, 204)
                    mgr.reply = (b"\xff\xd8new\xff\xd9", 6)
                    res = client.get("/api/capture/frame.jpg?after_seq=5")
                    self.assertEqual(res.status_code, 200)
                    self.assertEqual(res.headers.get("X-Frame-Seq"), "6")
                    self.assertEqual(res.content, b"\xff\xd8new\xff\xd9")
        self.assertEqual([c[0] for c in mgr.wait_calls], [5, 5])

    def test_capture_page_graceful_when_tether_not_installed(self):
        with tempfile.TemporaryDirectory() as tmp:
            with (
                _isolate_settings(Path(tmp)),
                patch.object(
                    camera_routes, "_import_tether", return_value=(None, RuntimeError)
                ),
            ):
                with TestClient(app) as client:
                    res = client.get("/capture")
                    self.assertEqual(res.status_code, 200)
                    self.assertIn("Tether mode not installed", res.text)

                    st = client.get("/api/capture/status")
                    self.assertEqual(st.status_code, 200)
                    self.assertFalse(st.json()["tether_available"])

    def test_capture_start_and_config_pass_valid_manager_kwargs(self):
        from fuji_tether.manager import CameraManager

        with tempfile.TemporaryDirectory() as tmp:
            mgr = CameraManager()
            with (
                _isolate_settings(Path(tmp)),
                patch.object(mgr, "start_streaming", return_value={"streaming": False}),
                patch.object(
                    camera_routes, "_get_manager", return_value=(mgr, RuntimeError)
                ),
            ):
                with TestClient(app) as client:
                    res = client.post(
                        "/api/capture/start",
                        json={
                            "source": "auto",
                            "capture_format": "jpg",
                            "split_spreads": True,
                            "auto_capture": False,
                            "enabled": False,
                            "manual_focus": True,
                        },
                    )
                    self.assertEqual(res.status_code, 200)
                    self.assertTrue(mgr._split_spreads)
                    # Partial config updates must not reset the active split mode.
                    partial = client.post(
                        "/api/capture/config", json={"capture_format": "jpg"}
                    )
                    self.assertEqual(partial.status_code, 200)
                    self.assertTrue(mgr._split_spreads)
                    cfg = client.post(
                        "/api/capture/config",
                        json={
                            "capture_format": "jpg",
                            "split_spreads": False,
                            "auto_capture": True,
                        },
                    )
                    self.assertEqual(cfg.status_code, 200)
                    self.assertFalse(mgr._split_spreads)


if __name__ == "__main__":
    unittest.main()
