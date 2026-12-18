Option Explicit
Dim shell, fs, root, python, server
Set shell = CreateObject("WScript.Shell")
Set fs = CreateObject("Scripting.FileSystemObject")
root = fs.GetParentFolderName(WScript.ScriptFullName)
python = fs.BuildPath(root, ".venv\Scripts\python.exe")
server = fs.BuildPath(root, "app\server.py")
If Not fs.FileExists(python) Or Not fs.FileExists(server) Then
    MsgBox "Project Python or the workbench is missing.", 48, "Short Video Workbench"
    WScript.Quit 1
End If
shell.CurrentDirectory = root
shell.Run Chr(34) & python & Chr(34) & " -B " & Chr(34) & server & Chr(34) & " --desktop", 0, False
