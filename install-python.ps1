# Проверить, 64-битная ли Windows (False = нужен 32-битный установщик)
[System.Environment]::Is64BitOperatingSystem

# Проверить размер скачанного файла (~25-30 МБ = норма, меньше = HTML-заглушка)
Get-Item "$env:USERPROFILE\Downloads\python-installer.exe" | Select-Object Length

# Снять блокировку "из интернета" и запустить
Unblock-File "$env:USERPROFILE\Downloads\python-installer.exe"
& "$env:USERPROFILE\Downloads\python-installer.exe"

# Если Windows 32-битная — скачать 32-битный установщик:
# Invoke-WebRequest -Uri "https://www.python.org/ftp/python/3.12.7/python-3.12.7-win32.exe" -OutFile "$env:USERPROFILE\Downloads\python-installer.exe"
# & "$env:USERPROFILE\Downloads\python-installer.exe"
