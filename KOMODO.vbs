' KOMODO - lanzador SIN ventana de terminal (doble clic).
' Usa pythonw.exe del entorno virtual (venv): no abre CMD y no hace falta activar nada.
Option Explicit
Dim sh, fso, dir, py, main, args, i
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
py = dir & "\venv\Scripts\pythonw.exe"
main = dir & "\main.py"

If Not fso.FileExists(py) Then
    MsgBox "No se encontro el entorno virtual (venv) de KOMODO." & vbCrLf & vbCrLf & _
           "Esperaba: " & py & vbCrLf & _
           "Crealo con:  python -m venv venv  y luego  pip install -r requirements.txt", 16, "KOMODO"
    WScript.Quit 1
End If

args = ""
For i = 0 To WScript.Arguments.Count - 1
    args = args & " """ & WScript.Arguments(i) & """"
Next

sh.CurrentDirectory = dir
' 1 = ventana normal de la aplicacion (pythonw no crea consola); False = no esperar a que termine
sh.Run """" & py & """ """ & main & """" & args, 1, False
