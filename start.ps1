param(
    [string]$Python = 'D:\python_env\jobhunter\python.exe',
    [int]$Port = 5003
)
Set-Location -LiteralPath $PSScriptRoot
& $Python -c "from app import create_app; create_app().run(host='127.0.0.1', port=$Port, debug=False, use_reloader=False)"
