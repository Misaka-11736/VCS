Set fso = CreateObject("Scripting.FileSystemObject")
scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
exePath = scriptDir & "\dist\VCS\VCS.exe"
Set sh = CreateObject("Shell.Application")
If fso.FileExists(exePath) Then
    sh.ShellExecute exePath, "", scriptDir & "\dist\VCS", "runas", 1
Else
    If fso.FileExists("C:\Python314\pythonw.exe") Then
        pythonwPath = "C:\Python314\pythonw.exe"
    Else
        pythonwPath = "pythonw.exe"
    End If
    sh.ShellExecute pythonwPath, """" & scriptDir & "\xuhuan_advisor.py""", scriptDir, "runas", 1
End If
