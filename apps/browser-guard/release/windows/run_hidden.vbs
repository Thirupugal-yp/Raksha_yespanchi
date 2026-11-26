' Run a .bat/.cmd with NO visible console window (employee laptop safe).
' Usage: wscript //B //Nologo run_hidden.vbs "C:\path\script.bat" [args...]
Option Explicit
Dim sh, i, cmd, arg
If WScript.Arguments.Count < 1 Then
  WScript.Quit 1
End If
Set sh = CreateObject("WScript.Shell")
cmd = "cmd.exe /d /q /c """ & Replace(WScript.Arguments(0), """", """""") & """"
For i = 1 To WScript.Arguments.Count - 1
  arg = WScript.Arguments(i)
  If InStr(arg, " ") > 0 Or InStr(arg, """") > 0 Then
    cmd = cmd & " """ & Replace(arg, """", """""") & """"
  Else
    cmd = cmd & " " & arg
  End If
Next
' 0 = hidden window, False = do not wait
sh.Run cmd, 0, False
WScript.Quit 0
