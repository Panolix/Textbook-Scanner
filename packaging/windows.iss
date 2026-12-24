; Per-user installation. Never delete or recursively uninstall user book/state folders.
#ifndef AppVersion
  #define AppVersion "1.2.7"
#endif
#ifndef AppDir
  #error Supply /DAppDir with the verified one-folder release directory
#endif
#ifndef Bootstrapper
  #error Supply /DBootstrapper with Microsoft's signed WebView2 bootstrapper
#endif
#ifndef OutputDirectory
  #define OutputDirectory "..\dist\release"
#endif

[Setup]
AppId={code:GetAppId}
UsePreviousLanguage=no
AppName=Textbook Scanner
AppVersion={#AppVersion}
AppVerName=Textbook Scanner {#AppVersion}
AppPublisher=Panagiotis Smponias
AppPublisherURL=https://github.com/Panolix/Textbook-Scanner
AppSupportURL=https://github.com/Panolix/Textbook-Scanner/issues
AppUpdatesURL=https://github.com/Panolix/Textbook-Scanner/releases
AppCopyright=Copyright © 2025-2026 Panagiotis Smponias. Licensed under CC BY-NC-SA 4.0.
DefaultDirName={localappdata}\Programs\Textbook Scanner
DefaultGroupName=Textbook Scanner
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
DisableDirPage=no
DisableProgramGroupPage=yes
AllowNoIcons=yes
WizardStyle=modern
LicenseFile=..\LICENSE
UninstallDisplayIcon={app}\Textbook Scanner.exe
SetupIconFile=..\assets\TextbookScanner.ico
OutputDir={#OutputDirectory}
OutputBaseFilename=TextbookScanner-{#AppVersion}-windows-x64-setup
VersionInfoVersion={#AppVersion}.0
VersionInfoCompany=Panagiotis Smponias
VersionInfoDescription=Textbook Scanner - camera pages to searchable PDF
VersionInfoProductName=Textbook Scanner
VersionInfoCopyright=Copyright © 2025-2026 Panagiotis Smponias. Licensed under CC BY-NC-SA 4.0.
Compression=lzma2/ultra64
SolidCompression=yes
CloseApplications=yes
CloseApplicationsFilter=Textbook Scanner.exe
RestartApplications=no
Uninstallable=yes

[Tasks]
Name: desktopicon; Description: "Create a desktop shortcut"; Flags: unchecked; Check: not IsTestMode

[Dirs]
Name: "{app}\data"; Flags: uninsneveruninstall
Name: "{app}\projects"; Flags: uninsneveruninstall

[Files]
Source: "{#AppDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "INSTALLATION.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "THIRD-PARTY-NOTICES.txt"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\NOTICE"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\COMMERCIAL.md"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\CLA.md"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\THIRD_PARTY_LICENSES.md"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "licenses\*"; DestDir: "{app}\docs\licenses"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "qt-linux-notice.txt"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\src\textbook_scanner\static\fonts\LICENSE.txt"; DestDir: "{app}\docs\fonts"; DestName: "Inter-LICENSE.txt"; Flags: ignoreversion
Source: "..\docs\RELEASE_{#AppVersion}.md"; DestDir: "{app}\docs"; DestName: "RELEASE_NOTES.md"; Flags: ignoreversion
Source: "{#Bootstrapper}"; DestDir: "{tmp}"; DestName: "MicrosoftEdgeWebview2Setup.exe"; Flags: dontcopy

[Icons]
Name: "{group}\Textbook Scanner"; Filename: "{app}\Textbook Scanner.exe"; WorkingDir: "{app}"; AppUserModelID: "Panolix.TextbookScanner"; Check: not IsTestMode
Name: "{group}\Uninstall Textbook Scanner"; Filename: "{uninstallexe}"; WorkingDir: "{app}"; Check: not IsTestMode
Name: "{autodesktop}\Textbook Scanner"; Filename: "{app}\Textbook Scanner.exe"; WorkingDir: "{app}"; AppUserModelID: "Panolix.TextbookScanner"; Tasks: desktopicon; Check: not IsTestMode

[Run]
Filename: "{app}\Textbook Scanner.exe"; WorkingDir: "{app}"; Description: "{cm:LaunchProgram,Textbook Scanner}"; Flags: nowait postinstall skipifsilent; Check: not IsTestMode

[Code]
function IsTestMode: Boolean;
begin
  Result := ExpandConstant('{param:TESTMODE|0}') = '1';
end;

function GetAppId(Param: String): String;
begin
  if IsTestMode then
    Result := 'Panolix.TextbookScanner.Test.' + ExpandConstant('{param:TESTID|manual}')
  else
    Result := 'Panolix.TextbookScanner';
end;

function RuntimeAt(RootKey: Integer): Boolean;
var
  Version: String;
begin
  Result := RegQueryStringValue(RootKey,
    'Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}',
    'pv', Version) and (Version <> '') and (Version <> '0.0.0.0');
end;

function WebView2Installed: Boolean;
begin
  Result := RuntimeAt(HKLM32) or RuntimeAt(HKCU32);
end;

function ExtractExePath(const Command: String): String;
var
  Trimmed: String;
  EndQuote, SpacePos: Integer;
begin
  Trimmed := Trim(Command);
  if Trimmed = '' then begin
    Result := '';
    Exit;
  end;
  if Trimmed[1] = '"' then begin
    Delete(Trimmed, 1, 1);
    EndQuote := Pos('"', Trimmed);
    if EndQuote > 0 then
      Result := Copy(Trimmed, 1, EndQuote - 1)
    else
      Result := Trimmed;
  end else begin
    SpacePos := Pos(' ', Trimmed);
    if SpacePos > 0 then
      Result := Copy(Trimmed, 1, SpacePos - 1)
    else
      Result := Trimmed;
  end;
end;

function NormalizedDir(const Path: String): String;
begin
  Result := RemoveBackslashUnlessRoot(Lowercase(Trim(Path)));
end;

procedure CleanupPreviousInstallAt(const RootKey: Integer; const ForceDifferentScope: Boolean);
var
  SubKey, OldDir, NewDir, UninstallCmd, Uninstaller: String;
  ExitCode: Integer;
begin
  SubKey := 'Software\Microsoft\Windows\CurrentVersion\Uninstall\Panolix.TextbookScanner_is1';
  if not RegQueryStringValue(RootKey, SubKey, 'UninstallString', UninstallCmd) then
    Exit;
  Uninstaller := ExtractExePath(UninstallCmd);
  if (Uninstaller = '') or not FileExists(Uninstaller) then
    Exit;
  if not RegQueryStringValue(RootKey, SubKey, 'InstallLocation', OldDir) then
    OldDir := ExtractFileDir(Uninstaller);
  NewDir := NormalizedDir(ExpandConstant('{app}'));
  if (not ForceDifferentScope) and (NormalizedDir(OldDir) = NewDir) then
    Exit;
  if WizardSilent or (MsgBox(
    'An earlier installation of Textbook Scanner was found at:' + #13#10 +
    OldDir + #13#10#13#10 +
    'Remove the old program files before installing here? (Your books and data folders are preserved.)',
    mbConfirmation, MB_YESNO) = IDYES) then
  begin
    Exec(Uninstaller, '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART', '', SW_HIDE, ewWaitUntilTerminated, ExitCode);
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Release: Cardinal;
  ExitCode: Integer;
begin
  Result := '';
  if not IsTestMode then begin
    CleanupPreviousInstallAt(HKCU, False);
    CleanupPreviousInstallAt(HKLM, True);
  end;
  if not RegQueryDWordValue(HKLM32, 'Software\Microsoft\NET Framework Setup\NDP\v4\Full', 'Release', Release)
     or (Release < 528040) then begin
    Result := 'Microsoft .NET Framework 4.8 or later is required. Install it using Windows Update, then run Setup again.';
    Exit;
  end;
  if not WebView2Installed then begin
    ExtractTemporaryFile('MicrosoftEdgeWebview2Setup.exe');
    if not Exec(ExpandConstant('{tmp}\MicrosoftEdgeWebview2Setup.exe'), '/silent /install',
       '', SW_HIDE, ewWaitUntilTerminated, ExitCode) then begin
      Result := 'Microsoft WebView2 Runtime setup could not start. Install the Evergreen Runtime from Microsoft and retry.';
      Exit;
    end;
    if not WebView2Installed then
      Result := 'Microsoft WebView2 Runtime was not installed successfully. An internet connection is needed when the Runtime is missing. Install it from Microsoft, then retry.';
  end;
end;
