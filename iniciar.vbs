' Mantiene el bot andando sin ventana: si se cierra, lo vuelve a abrir a los 30 segundos.
' Para frenarlo: detener.ps1
Set sh = CreateObject("WScript.Shell")
sh.CurrentDirectory = CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName)
Do
  sh.Run "pythonw bot.py", 0, True
  WScript.Sleep 30000
Loop
