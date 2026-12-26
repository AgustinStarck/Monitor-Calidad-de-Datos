#ifndef BundleDir
  #define BundleDir "..\..\dist\DataQualityLab"
#endif
#ifndef ReleaseDir
  #define ReleaseDir "..\..\dist"
#endif
[Setup]
AppId={{8DBAE1C7-57A9-43F3-A2F7-8B41C5D14E0E}
AppName=Data Quality Lab
AppVersion=1.0.0
AppVerName=Data Quality Lab 1.0.0
AppPublisher=Data Quality Lab
DefaultDirName={localappdata}\Programs\Data Quality Lab
DefaultGroupName=Data Quality Lab
DisableProgramGroupPage=yes
AllowNoIcons=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir={#ReleaseDir}
OutputBaseFilename=DataQualityLab-1.0.0-Windows-x64-Setup
Compression=lzma2/fast
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\DataQualityLab.exe
VersionInfoVersion=1.0.0.0
VersionInfoProductName=Data Quality Lab
VersionInfoDescription=Instalador de Data Quality Lab
UsePreviousAppDir=yes

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked

[Files]
Source: "{#BundleDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Data Quality Lab"; Filename: "{app}\DataQualityLab.exe"
Name: "{group}\Documentación de Data Quality Lab"; Filename: "{app}\manuales\index.html"; Languages: spanish
Name: "{group}\Data Quality Lab Documentation"; Filename: "{app}\manuales\index.html"; Languages: english
Name: "{autodesktop}\Data Quality Lab"; Filename: "{app}\DataQualityLab.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\DataQualityLab.exe"; Description: "{cm:LaunchProgram,Data Quality Lab}"; Flags: nowait postinstall skipifsilent
