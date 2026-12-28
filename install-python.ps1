Invoke-WebRequest -Uri "https://www.python.org/ftp/python/3.12.7/python-3.12.7-amd64.exe" -OutFile "$env:USERPROFILE\Downloads\python-installer.exe"
& "$env:USERPROFILE\Downloads\python-installer.exe"
