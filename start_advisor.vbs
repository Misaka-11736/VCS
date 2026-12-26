Set fso = CreateObject("Scripting.FileSystemObject")
scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
If fso.FileExists("C:\Python314\pythonw.exe") Then
    pythonwPath = "C:\Python314\pythonw.exe"
Else
    pythonwPath = "pythonw.exe"
End If
Set sh = CreateObject("Shell.Application")
sh.ShellExecute pythonwPath, """" & scriptDir & "\xuhuan_advisor.py""", scriptDir, "runas", 1
