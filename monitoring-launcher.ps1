#requires -Version 5.1

# ============================================================
# MONITORING LAUNCHER v3.0 - SAFE DUTY DASHBOARD
# Windows PowerShell 5.1 / WinForms
#
# Network behaviour is intentionally limited:
# - Checks only hosts explicitly entered by the operator.
# - Performs one TCP connection attempt to the URL's own port.
# - Sends no HTTP requests, credentials, commands, or payloads.
# - No port ranges, subnet scans, background polling, or remediation.
# - All configuration, checklist data and logs stay in local AppData.
#
# v3.1: links open sequentially with a delay ($OpenDelayMs) so that
# KeePass auto-type has time to fill credentials on each page.
# ============================================================

$ErrorActionPreference = 'Stop'

try {
    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing
    [System.Windows.Forms.Application]::EnableVisualStyles()
}
catch {
    Write-Host ("Не удалось загрузить Windows Forms: {0}" -f $_.Exception.Message) -ForegroundColor Red
    Read-Host 'Нажмите Enter для выхода' | Out-Null
    exit 1
}

# --------------------------- CONFIG --------------------------
$script:AppName = 'Monitoring Launcher'
$script:Version = '3.1'
$script:DataDirectory = Join-Path $env:APPDATA 'MonitoringLauncher'
$script:ConfigPath = Join-Path $script:DataDirectory 'links.json'
$script:ChecklistPath = Join-Path $script:DataDirectory 'checklist.json'
$script:JournalPath = Join-Path $script:DataDirectory 'events.jsonl'
$script:CategoryKeys = @('Charts', 'SVBO', 'NSD')
$script:CheckTimeoutMs = 1200
$script:OpenDelayMs = 4000

$script:CategoryInfo = @{
    Charts = @{ Title = 'Графики и мониторинг'; Short = 'CHARTS'; Subtitle = 'Zabbix / Grafana / другие адреса' }
    SVBO   = @{ Title = 'SVBO и транзакции'; Short = 'SVBO'; Subtitle = 'SVBO / Transaction monitoring' }
    NSD    = @{ Title = 'НСД'; Short = 'NSD'; Subtitle = 'Система НСД' }
}

$script:ChecklistItems = @(
    'Проверить доступность мониторинговых систем',
    'Проверить доступность SVBO и транзакционных систем',
    'Проверить доступность НСД',
    'Ознакомиться с журналом предыдущей смены',
    'Зафиксировать замечания и незакрытые вопросы',
    'Подготовить информацию для передачи следующей смене'
)

$script:Colors = @{
    Background = [System.Drawing.Color]::FromArgb(49, 51, 56)
    Panel      = [System.Drawing.Color]::FromArgb(43, 45, 49)
    PanelDark  = [System.Drawing.Color]::FromArgb(30, 31, 34)
    Input      = [System.Drawing.Color]::FromArgb(30, 31, 34)
    Text       = [System.Drawing.Color]::FromArgb(242, 243, 245)
    Muted      = [System.Drawing.Color]::FromArgb(181, 186, 193)
    Accent     = [System.Drawing.Color]::FromArgb(88, 101, 242)
    AccentHover= [System.Drawing.Color]::FromArgb(71, 82, 196)
    Green      = [System.Drawing.Color]::FromArgb(59, 165, 92)
    Red        = [System.Drawing.Color]::FromArgb(237, 66, 69)
    Amber      = [System.Drawing.Color]::FromArgb(250, 166, 26)
    Border     = [System.Drawing.Color]::FromArgb(65, 68, 74)
}

$script:Links = [ordered]@{ Charts = @(); SVBO = @(); NSD = @() }
$script:ChecklistState = @{}
$script:ChecklistControls = @{}
$script:CardControls = @{}
$script:ChecklistProgressLabel = $null
$script:StatusLabel = $null
$script:MainForm = $null
$script:StatusGrid = $null
$script:JournalGrid = $null
$script:HandoverText = $null
$script:SettingsEditors = @{}
$script:LastCheckSummary = @{}
$script:OpenQueue = $null
$script:OpenQueueIndex = 0
$script:OpenQueueKey = ''
$script:OpenTimer = $null

# ------------------------- COMMON HELPERS --------------------
function Ensure-DataDirectory {
    if (-not (Test-Path -LiteralPath $script:DataDirectory -PathType Container)) {
        New-Item -Path $script:DataDirectory -ItemType Directory -Force -ErrorAction Stop | Out-Null
    }
}

function New-Label {
    param(
        [string]$Text,
        [int]$X,
        [int]$Y,
        [int]$Width,
        [int]$Height,
        [System.Drawing.Color]$Color,
        [float]$Size = 9,
        [System.Drawing.FontStyle]$Style = [System.Drawing.FontStyle]::Regular
    )
    $control = New-Object System.Windows.Forms.Label
    $control.Text = $Text
    $control.Location = [System.Drawing.Point]::new($X, $Y)
    $control.Size = [System.Drawing.Size]::new($Width, $Height)
    $control.ForeColor = $Color
    $control.BackColor = [System.Drawing.Color]::Transparent
    $control.Font = [System.Drawing.Font]::new('Segoe UI', $Size, $Style)
    $control.TextAlign = [System.Drawing.ContentAlignment]::MiddleLeft
    $control.AutoEllipsis = $true
    return $control
}

function New-Button {
    param(
        [string]$Text,
        [int]$X,
        [int]$Y,
        [int]$Width,
        [int]$Height,
        [System.Drawing.Color]$BackColor,
        [System.Drawing.Color]$ForeColor = [System.Drawing.Color]::White
    )
    $control = New-Object System.Windows.Forms.Button
    $control.Text = $Text
    $control.Location = [System.Drawing.Point]::new($X, $Y)
    $control.Size = [System.Drawing.Size]::new($Width, $Height)
    $control.BackColor = $BackColor
    $control.ForeColor = $ForeColor
    $control.FlatStyle = [System.Windows.Forms.FlatStyle]::Flat
    $control.FlatAppearance.BorderSize = 0
    $control.FlatAppearance.MouseOverBackColor = $script:Colors.AccentHover
    $control.Font = [System.Drawing.Font]::new('Segoe UI', 8.5, [System.Drawing.FontStyle]::Bold)
    $control.Cursor = [System.Windows.Forms.Cursors]::Hand
    $control.UseVisualStyleBackColor = $false
    return $control
}

function Set-Status {
    param([string]$Text, [System.Drawing.Color]$Color = $script:Colors.Muted)
    if ($null -ne $script:StatusLabel) {
        $script:StatusLabel.Text = $Text
        $script:StatusLabel.ForeColor = $Color
    }
}

function Write-LocalLog {
    param(
        [string]$Category,
        [string]$HostName,
        [string]$Port,
        [string]$Result,
        [string]$Details
    )
    try {
        Ensure-DataDirectory
        # Do not store full URLs, query strings, tokens, or credentials.
        $entry = [pscustomobject]@{
            Time = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
            Category = $Category
            Host = $HostName
            Port = $Port
            Result = $Result
            Details = $Details
        }
        $line = ConvertTo-Json -InputObject $entry -Compress -Depth 3
        $encoding = New-Object System.Text.UTF8Encoding($false)
        [System.IO.File]::AppendAllText($script:JournalPath, ($line + [Environment]::NewLine), $encoding)
    }
    catch {
        # Logging is best-effort. It must never stop the launcher.
    }
}

# -------------------------- URL HANDLING ---------------------
function ConvertTo-NormalizedUrl {
    param([Parameter(Mandatory = $true)][string]$Value)
    $candidate = $Value.Trim()
    if ([string]::IsNullOrWhiteSpace($candidate)) { throw 'Пустой адрес.' }

    if ($candidate -notmatch '^[a-zA-Z][a-zA-Z0-9+.-]*://') {
        $candidate = 'https://' + $candidate
    }

    $uri = $null
    $valid = [System.Uri]::TryCreate($candidate, [System.UriKind]::Absolute, [ref]$uri)
    if (-not $valid) { throw 'Некорректный адрес.' }
    if (($uri.Scheme -ne 'http') -and ($uri.Scheme -ne 'https')) {
        throw 'Разрешены только HTTP и HTTPS.'
    }
    if ([string]::IsNullOrWhiteSpace($uri.Host)) { throw 'Не найдено имя сервера.' }
    if (-not [string]::IsNullOrEmpty($uri.UserInfo)) {
        throw 'Не указывайте логин или пароль внутри URL.'
    }
    return $uri
}

# ------------------------ CONFIGURATION ----------------------
function Load-Configuration {
    if (-not (Test-Path -LiteralPath $script:ConfigPath -PathType Leaf)) { return }
    try {
        $raw = Get-Content -LiteralPath $script:ConfigPath -Raw -Encoding UTF8 -ErrorAction Stop
        if ([string]::IsNullOrWhiteSpace($raw)) { return }
        $config = ConvertFrom-Json -InputObject $raw -ErrorAction Stop
        foreach ($key in $script:CategoryKeys) {
            $property = $config.PSObject.Properties[$key]
            if ($null -eq $property) { continue }
            $items = New-Object 'System.Collections.Generic.List[string]'
            foreach ($value in @($property.Value)) {
                if (($null -ne $value) -and (-not [string]::IsNullOrWhiteSpace([string]$value))) {
                    $items.Add(([string]$value).Trim())
                }
            }
            $script:Links[$key] = [string[]]$items.ToArray()
        }
    }
    catch {
        [System.Windows.Forms.MessageBox]::Show(
            ("Не удалось прочитать настройки:`r`n{0}`r`n`r`nОткройте «Настроить ссылки» и сохраните адреса заново." -f $_.Exception.Message),
            $script:AppName,
            [System.Windows.Forms.MessageBoxButtons]::OK,
            [System.Windows.Forms.MessageBoxIcon]::Warning
        ) | Out-Null
    }
}

function Save-Configuration {
    param([System.Collections.IDictionary]$Configuration)
    $tempPath = $script:ConfigPath + '.tmp'
    try {
        Ensure-DataDirectory
        $data = [ordered]@{
            Charts = [string[]]@($Configuration['Charts'])
            SVBO = [string[]]@($Configuration['SVBO'])
            NSD = [string[]]@($Configuration['NSD'])
        }
        $json = ConvertTo-Json -InputObject $data -Depth 4
        Set-Content -LiteralPath $tempPath -Value $json -Encoding UTF8 -ErrorAction Stop
        Move-Item -LiteralPath $tempPath -Destination $script:ConfigPath -Force -ErrorAction Stop
        return $true
    }
    catch {
        if (Test-Path -LiteralPath $tempPath) {
            Remove-Item -LiteralPath $tempPath -Force -ErrorAction SilentlyContinue
        }
        [System.Windows.Forms.MessageBox]::Show(
            ("Не удалось сохранить настройки:`r`n{0}" -f $_.Exception.Message),
            $script:AppName,
            [System.Windows.Forms.MessageBoxButtons]::OK,
            [System.Windows.Forms.MessageBoxIcon]::Error
        ) | Out-Null
        return $false
    }
}

# ------------------------- SAFE TCP CHECK --------------------
function Test-ConfiguredEndpoint {
    param([System.Uri]$Uri, [int]$TimeoutMs = 1200)
    $client = $null
    $asyncResult = $null
    $watch = [System.Diagnostics.Stopwatch]::StartNew()
    try {
        # One TCP connection to the exact host and port in the saved URL.
        # No request body, credentials, commands, or port-range probing.
        $client = New-Object System.Net.Sockets.TcpClient
        $asyncResult = $client.BeginConnect($Uri.DnsSafeHost, $Uri.Port, $null, $null)
        if (-not $asyncResult.AsyncWaitHandle.WaitOne($TimeoutMs, $false)) {
            $watch.Stop()
            return [pscustomobject]@{ Success = $false; Milliseconds = $watch.ElapsedMilliseconds; Details = 'Таймаут TCP-соединения' }
        }
        $client.EndConnect($asyncResult)
        $watch.Stop()
        return [pscustomobject]@{ Success = $true; Milliseconds = $watch.ElapsedMilliseconds; Details = 'TCP-порт отвечает' }
    }
    catch {
        $watch.Stop()
        $message = $_.Exception.Message
        if ($message.Length -gt 160) { $message = $message.Substring(0, 160) }
        return [pscustomobject]@{ Success = $false; Milliseconds = $watch.ElapsedMilliseconds; Details = $message }
    }
    finally {
        if ($null -ne $asyncResult) {
            try { $asyncResult.AsyncWaitHandle.Close() } catch { }
        }
        if ($null -ne $client) {
            try { $client.Close() } catch { }
        }
    }
}

# --------------------- SEQUENTIAL URL OPENING ----------------
# Links are opened one at a time through a WinForms timer so the
# UI stays responsive and KeePass auto-type has time to fill
# credentials on each page before the next one opens.
function Open-Category {
    param([ValidateSet('Charts', 'SVBO', 'NSD')][string]$Key)
    $urls = @($script:Links[$Key])
    if ($urls.Count -eq 0) {
        [System.Windows.Forms.MessageBox]::Show(
            ("Для раздела «{0}» не сохранены адреса." -f $script:CategoryInfo[$Key].Title),
            $script:AppName,
            [System.Windows.Forms.MessageBoxButtons]::OK,
            [System.Windows.Forms.MessageBoxIcon]::Information
        ) | Out-Null
        return
    }

    $script:OpenQueue = $urls
    $script:OpenQueueIndex = 0
    $script:OpenQueueKey = $Key
    Open-NextQueuedUrl
}

function Open-NextQueuedUrl {
    if ($null -eq $script:OpenQueue) { return }

    if ($script:OpenQueueIndex -ge $script:OpenQueue.Count) {
        $doneKey = $script:OpenQueueKey
        $script:OpenQueue = $null
        $script:OpenQueueIndex = 0
        Set-Status ("Все ссылки раздела «{0}» открыты." -f $script:CategoryInfo[$doneKey].Title) $script:Colors.Green
        return
    }

    $raw = $script:OpenQueue[$script:OpenQueueIndex]
    $script:OpenQueueIndex++
    try {
        $uri = ConvertTo-NormalizedUrl -Value ([string]$raw)
        $startInfo = New-Object System.Diagnostics.ProcessStartInfo
        $startInfo.FileName = $uri.AbsoluteUri
        $startInfo.UseShellExecute = $true
        [System.Diagnostics.Process]::Start($startInfo) | Out-Null
        Write-LocalLog -Category $script:OpenQueueKey -HostName $uri.Host -Port ([string]$uri.Port) -Result 'AUTO_OPEN' -Details ("Автооткрытие {0} из {1}" -f $script:OpenQueueIndex, $script:OpenQueue.Count)
        Set-Status ("Открыто {0} из {1}: {2} — ждите автозаполнения KeePass..." -f $script:OpenQueueIndex, $script:OpenQueue.Count, $uri.Host) $script:Colors.Accent
    }
    catch {
        Write-LocalLog -Category $script:OpenQueueKey -HostName '' -Port '' -Result 'OPEN_ERROR' -Details $_.Exception.Message
        Set-Status ("Ошибка открытия: {0}" -f $_.Exception.Message) $script:Colors.Red
    }

    # Schedule the next link even after an error so the queue never stalls.
    $script:OpenTimer.Stop()
    $script:OpenTimer.Start()
}

function Check-Category {
    param([ValidateSet('Charts', 'SVBO', 'NSD')][string]$Key)
    $urls = @($script:Links[$Key])
    if ($urls.Count -eq 0) {
        Set-Status ("Нет сохранённых адресов для проверки: {0}" -f $script:CategoryInfo[$Key].Title) $script:Colors.Amber
        return
    }

    $script:MainForm.Cursor = [System.Windows.Forms.Cursors]::WaitCursor
    $script:StatusGrid.Rows.Clear()
    $successCount = 0
    $failCount = 0
    try {
        foreach ($raw in $urls) {
            try {
                $uri = ConvertTo-NormalizedUrl -Value ([string]$raw)
                $result = Test-ConfiguredEndpoint -Uri $uri -TimeoutMs $script:CheckTimeoutMs
                if ($result.Success) {
                    $state = 'TCP доступен'
                    $successCount++
                    $statusColor = $script:Colors.Green
                    $logResult = 'TCP_OK'
                }
                else {
                    $state = 'Нет соединения'
                    $failCount++
                    $statusColor = $script:Colors.Red
                    $logResult = 'TCP_FAILED'
                }
                $rowIndex = $script:StatusGrid.Rows.Add(
                    $script:CategoryInfo[$Key].Short,
                    $uri.Host,
                    [string]$uri.Port,
                    $state,
                    ([string]$result.Milliseconds + ' ms'),
                    $result.Details
                )
                $script:StatusGrid.Rows[$rowIndex].Cells[3].Style.ForeColor = $statusColor
                $script:LastCheckSummary[$Key] = ("{0} доступно, {1} ошибок; {2}" -f $successCount, $failCount, (Get-Date).ToString('HH:mm:ss'))
                Write-LocalLog -Category $Key -HostName $uri.Host -Port ([string]$uri.Port) -Result $logResult -Details $result.Details
            }
            catch {
                $failCount++
                $rowIndex = $script:StatusGrid.Rows.Add($script:CategoryInfo[$Key].Short, [string]$raw, '', 'Некорректный URL', '', $_.Exception.Message)
                $script:StatusGrid.Rows[$rowIndex].Cells[3].Style.ForeColor = $script:Colors.Red
                Write-LocalLog -Category $Key -HostName '' -Port '' -Result 'INVALID_URL' -Details $_.Exception.Message
            }
        }
    }
    finally {
        $script:MainForm.Cursor = [System.Windows.Forms.Cursors]::Default
    }

    $summary = ("{0}: TCP доступно {1}, недоступно {2}. Проверка {3}." -f $script:CategoryInfo[$Key].Title, $successCount, $failCount, (Get-Date).ToString('HH:mm:ss'))
    if ($failCount -eq 0) {
        Set-Status $summary $script:Colors.Green
    }
    elseif ($successCount -eq 0) {
        Set-Status $summary $script:Colors.Red
    }
    else {
        Set-Status $summary $script:Colors.Amber
    }

    Refresh-Journal
}

# ------------------------- CHECKLIST -------------------------
function Load-Checklist {
    $today = (Get-Date).ToString('yyyy-MM-dd')
    $script:ChecklistState = @{}
    foreach ($item in $script:ChecklistItems) { $script:ChecklistState[$item] = $false }
    if (-not (Test-Path -LiteralPath $script:ChecklistPath -PathType Leaf)) { return }
    try {
        $raw = Get-Content -LiteralPath $script:ChecklistPath -Raw -Encoding UTF8
        if ([string]::IsNullOrWhiteSpace($raw)) { return }
        $saved = ConvertFrom-Json -InputObject $raw
        if ([string]$saved.Date -ne $today) { return }
        foreach ($entry in @($saved.Items)) {
            if (($null -ne $entry.Name) -and $script:ChecklistState.ContainsKey([string]$entry.Name)) {
                $script:ChecklistState[[string]$entry.Name] = [bool]$entry.Done
            }
        }
    }
    catch {
        # A damaged checklist file does not prevent the launcher from starting.
    }
}

function Save-Checklist {
    try {
        Ensure-DataDirectory
        $items = @()
        foreach ($item in $script:ChecklistItems) {
            $done = $false
            if ($script:ChecklistState.ContainsKey($item)) { $done = [bool]$script:ChecklistState[$item] }
            $items += [pscustomobject]@{ Name = $item; Done = $done }
        }
        $data = [pscustomobject]@{ Date = (Get-Date).ToString('yyyy-MM-dd'); Items = $items }
        $json = ConvertTo-Json -InputObject $data -Depth 5
        Set-Content -LiteralPath $script:ChecklistPath -Value $json -Encoding UTF8 -ErrorAction Stop
        Update-ChecklistProgress
    }
    catch {
        Set-Status ("Не удалось сохранить чек-лист: {0}" -f $_.Exception.Message) $script:Colors.Red
    }
}

function Update-ChecklistProgress {
    if ($null -eq $script:ChecklistProgressLabel) { return }
    $doneCount = 0
    foreach ($item in $script:ChecklistItems) {
        if ($script:ChecklistState.ContainsKey($item) -and $script:ChecklistState[$item]) { $doneCount++ }
    }
    $script:ChecklistProgressLabel.Text = ("Выполнено: {0} из {1}" -f $doneCount, $script:ChecklistItems.Count)
}

# -------------------------- JOURNAL --------------------------
function Refresh-Journal {
    if ($null -eq $script:JournalGrid) { return }
    $script:JournalGrid.Rows.Clear()
    if (-not (Test-Path -LiteralPath $script:JournalPath -PathType Leaf)) { return }
    try {
        $lines = @(Get-Content -LiteralPath $script:JournalPath -Tail 250 -ErrorAction Stop)
        [array]::Reverse($lines)
        foreach ($line in $lines) {
            if ([string]::IsNullOrWhiteSpace($line)) { continue }
            try {
                $entry = ConvertFrom-Json -InputObject $line -ErrorAction Stop
                [void]$script:JournalGrid.Rows.Add(
                    [string]$entry.Time,
                    [string]$entry.Category,
                    [string]$entry.Host,
                    [string]$entry.Port,
                    [string]$entry.Result,
                    [string]$entry.Details
                )
            }
            catch { }
        }
    }
    catch {
        Set-Status ("Не удалось прочитать журнал: {0}" -f $_.Exception.Message) $script:Colors.Red
    }
}

# ----------------------- HANDOVER REPORT ---------------------
function Export-HandoverReport {
    $dialog = New-Object System.Windows.Forms.SaveFileDialog
    $dialog.Title = 'Сохранить отчёт о передаче смены'
    $dialog.Filter = 'Текстовый файл (*.txt)|*.txt'
    $dialog.FileName = ('Handover_{0}.txt' -f (Get-Date).ToString('yyyyMMdd_HHmm'))
    $dialog.OverwritePrompt = $true
    if ($dialog.ShowDialog($script:MainForm) -ne [System.Windows.Forms.DialogResult]::OK) { return }

    $done = 0
    $checkLines = @()
    foreach ($item in $script:ChecklistItems) {
        $isDone = $false
        if ($script:ChecklistState.ContainsKey($item)) { $isDone = [bool]$script:ChecklistState[$item] }
        if ($isDone) { $done++ }
        $mark = '[ ]'
        if ($isDone) { $mark = '[x]' }
        $checkLines += ('{0} {1}' -f $mark, $item)
    }

    $systemLines = @()
    foreach ($key in $script:CategoryKeys) {
        $summary = 'Проверка не выполнялась в этой сессии.'
        if ($script:LastCheckSummary.ContainsKey($key)) { $summary = [string]$script:LastCheckSummary[$key] }
        $systemLines += ('{0}: {1}' -f $script:CategoryInfo[$key].Title, $summary)
    }

    $notes = ''
    if ($null -ne $script:HandoverText) { $notes = $script:HandoverText.Text }

    $content = @"
MONITORING LAUNCHER - ОТЧЁТ О ПЕРЕДАЧЕ СМЕНЫ
Дата формирования: $(Get-Date -Format 'dd.MM.yyyy HH:mm:ss')

СОСТОЯНИЕ ПРОВЕРОК
$([string]::Join([Environment]::NewLine, $systemLines))

ЧЕК-ЛИСТ
Выполнено: $done из $($script:ChecklistItems.Count)
$([string]::Join([Environment]::NewLine, $checkLines))

ЗАМЕЧАНИЯ И НЕЗАКРЫТЫЕ ВОПРОСЫ
$notes

Примечание: проверка TCP подтверждает только возможность установить TCP-соединение с указанным хостом и портом. Она не подтверждает корректную работу приложения.
"@

    try {
        $encoding = New-Object System.Text.UTF8Encoding($true)
        [System.IO.File]::WriteAllText($dialog.FileName, $content, $encoding)
        Write-LocalLog -Category 'HANDOVER' -HostName '' -Port '' -Result 'REPORT_EXPORTED' -Details 'Отчёт о передаче смены сохранён локально'
        Set-Status 'Отчёт о передаче смены сохранён.' $script:Colors.Green
        [System.Windows.Forms.MessageBox]::Show(
            'Отчёт успешно сохранён.',
            $script:AppName,
            [System.Windows.Forms.MessageBoxButtons]::OK,
            [System.Windows.Forms.MessageBoxIcon]::Information
        ) | Out-Null
        Refresh-Journal
    }
    catch {
        [System.Windows.Forms.MessageBox]::Show(
            ("Не удалось сохранить отчёт:`r`n{0}" -f $_.Exception.Message),
            $script:AppName,
            [System.Windows.Forms.MessageBoxButtons]::OK,
            [System.Windows.Forms.MessageBoxIcon]::Error
        ) | Out-Null
    }
}

# ------------------------- SETTINGS DIALOG -------------------
function Show-LinkSettings {
    $form = New-Object System.Windows.Forms.Form
    $form.Text = 'Настройка ссылок'
    $form.StartPosition = [System.Windows.Forms.FormStartPosition]::CenterParent
    $form.Size = [System.Drawing.Size]::new(760, 590)
    $form.MinimumSize = [System.Drawing.Size]::new(760, 590)
    $form.MaximumSize = [System.Drawing.Size]::new(760, 590)
    $form.FormBorderStyle = [System.Windows.Forms.FormBorderStyle]::FixedDialog
    $form.MaximizeBox = $false
    $form.BackColor = $script:Colors.Background
    $form.ForeColor = $script:Colors.Text

    $heading = New-Label 'НАСТРОЙКА РАБОЧИХ ССЫЛОК' 22 18 680 30 $script:Colors.Text 15 ([System.Drawing.FontStyle]::Bold)
    $hint = New-Label 'Каждый адрес — с новой строки. Поддерживаются HTTP и HTTPS. Логин и пароль в URL не указывайте.' 23 52 690 32 $script:Colors.Muted 8
    $form.Controls.Add($heading)
    $form.Controls.Add($hint)

    $script:SettingsEditors = @{}
    $sections = @(
        @{ Key = 'Charts'; Caption = 'CHARTS — ГРАФИКИ И МОНИТОРИНГ'; Y = 95 },
        @{ Key = 'SVBO'; Caption = 'SVBO — ТРАНЗАКЦИИ'; Y = 225 },
        @{ Key = 'NSD'; Caption = 'НСД'; Y = 355 }
    )
    foreach ($section in $sections) {
        $label = New-Label $section.Caption 24 $section.Y 680 22 $script:Colors.Text 9 ([System.Drawing.FontStyle]::Bold)
        $box = New-Object System.Windows.Forms.TextBox
        $box.Location = [System.Drawing.Point]::new(24, ($section.Y + 25))
        $box.Size = [System.Drawing.Size]::new(690, 90)
        $box.Multiline = $true
        $box.AcceptsReturn = $true
        $box.ScrollBars = [System.Windows.Forms.ScrollBars]::Vertical
        $box.WordWrap = $false
        $box.BackColor = $script:Colors.Input
        $box.ForeColor = $script:Colors.Text
        $box.BorderStyle = [System.Windows.Forms.BorderStyle]::FixedSingle
        $box.Font = [System.Drawing.Font]::new('Consolas', 9)
        $box.Text = [string]::Join("`r`n", [string[]]@($script:Links[$section.Key]))
        $form.Controls.Add($label)
        $form.Controls.Add($box)
        $script:SettingsEditors[$section.Key] = $box
    }

    $cancel = New-Button 'ОТМЕНА' 450 505 115 36 $script:Colors.Panel $script:Colors.Text
    $cancel.Add_Click({ $form.Close() })
    $save = New-Button 'СОХРАНИТЬ' 580 505 134 36 $script:Colors.Accent [System.Drawing.Color]::White
    $save.Add_Click({
        $newConfig = [ordered]@{ Charts = @(); SVBO = @(); NSD = @() }
        $errors = New-Object 'System.Collections.Generic.List[string]'
        foreach ($key in $script:CategoryKeys) {
            $unique = New-Object 'System.Collections.Generic.List[string]'
            $lines = $script:SettingsEditors[$key].Text -split '\r?\n'
            $lineNumber = 0
            foreach ($line in $lines) {
                $lineNumber++
                $candidate = ([string]$line).Trim()
                if ([string]::IsNullOrWhiteSpace($candidate) -or $candidate.StartsWith('#')) { continue }
                try {
                    $uri = ConvertTo-NormalizedUrl -Value $candidate
                    if (-not $unique.Contains($uri.AbsoluteUri)) { $unique.Add($uri.AbsoluteUri) }
                }
                catch {
                    $errors.Add(("{0}, строка {1}: {2} — {3}" -f $script:CategoryInfo[$key].Title, $lineNumber, $candidate, $_.Exception.Message))
                }
            }
            $newConfig[$key] = [string[]]$unique.ToArray()
        }
        if ($errors.Count -gt 0) {
            [System.Windows.Forms.MessageBox]::Show(
                ("Исправьте адреса перед сохранением:`r`n`r`n{0}" -f [string]::Join("`r`n", $errors.ToArray())),
                $script:AppName,
                [System.Windows.Forms.MessageBoxButtons]::OK,
                [System.Windows.Forms.MessageBoxIcon]::Warning
            ) | Out-Null
            return
        }
        if (Save-Configuration -Configuration $newConfig) {
            $script:Links = $newConfig
            Update-Dashboard
            Set-Status 'Ссылки успешно сохранены.' $script:Colors.Green
            $form.Close()
        }
    })
    $form.Controls.Add($cancel)
    $form.Controls.Add($save)
    $form.AcceptButton = $save
    $form.CancelButton = $cancel
    [void]$form.ShowDialog($script:MainForm)
}

# ------------------------- MAIN WINDOW -----------------------
$main = New-Object System.Windows.Forms.Form
$script:MainForm = $main
$main.Text = 'MONITORING LAUNCHER v3.1 - SAFE DUTY DASHBOARD'
$main.StartPosition = [System.Windows.Forms.FormStartPosition]::CenterScreen
$main.Size = [System.Drawing.Size]::new(1000, 720)
$main.MinimumSize = [System.Drawing.Size]::new(900, 650)
$main.BackColor = $script:Colors.Background
$main.ForeColor = $script:Colors.Text
$main.Font = [System.Drawing.Font]::new('Segoe UI', 9)

$header = New-Object System.Windows.Forms.Panel
$header.Location = [System.Drawing.Point]::new(0, 0)
$header.Size = [System.Drawing.Size]::new(984, 82)
$header.Anchor = [System.Windows.Forms.AnchorStyles]::Top -bor [System.Windows.Forms.AnchorStyles]::Left -bor [System.Windows.Forms.AnchorStyles]::Right
$header.BackColor = $script:Colors.PanelDark
$main.Controls.Add($header)

$headerTitle = New-Label 'MONITORING LAUNCHER' 22 12 520 32 $script:Colors.Text 18 ([System.Drawing.FontStyle]::Bold)
$headerSubtitle = New-Label 'Панель дежурного инженера • безопасные локальные инструменты' 24 46 650 22 $script:Colors.Muted 8
$header.Controls.Add($headerTitle)
$header.Controls.Add($headerSubtitle)

$settingsButton = New-Button 'НАСТРОИТЬ ССЫЛКИ' 760 21 200 40 $script:Colors.Accent [System.Drawing.Color]::White
$settingsButton.Anchor = [System.Windows.Forms.AnchorStyles]::Top -bor [System.Windows.Forms.AnchorStyles]::Right
$settingsButton.Add_Click({ Show-LinkSettings })
$header.Controls.Add($settingsButton)

$tabs = New-Object System.Windows.Forms.TabControl
$tabs.Location = [System.Drawing.Point]::new(16, 94)
$tabs.Size = [System.Drawing.Size]::new(952, 555)
$tabs.Anchor = [System.Windows.Forms.AnchorStyles]::Top -bor [System.Windows.Forms.AnchorStyles]::Bottom -bor [System.Windows.Forms.AnchorStyles]::Left -bor [System.Windows.Forms.AnchorStyles]::Right
$tabs.Font = [System.Drawing.Font]::new('Segoe UI', 9)
$main.Controls.Add($tabs)

# ------------------------- SYSTEMS TAB -----------------------
$systemsTab = New-Object System.Windows.Forms.TabPage
$systemsTab.Text = 'Системы'
$systemsTab.BackColor = $script:Colors.Background
$tabs.TabPages.Add($systemsTab) | Out-Null

$systemIntro = New-Label 'Открывайте сохранённые адреса или вручную проверяйте TCP-порт заданного сервера. Прямое TCP-соединение может быть недоступно при обязательном прокси.' 16 12 900 26 $script:Colors.Muted 9
$systemsTab.Controls.Add($systemIntro)

$systemRows = @(
    @{ Key = 'Charts'; Y = 50 },
    @{ Key = 'SVBO'; Y = 126 },
    @{ Key = 'NSD'; Y = 202 }
)
foreach ($row in $systemRows) {
    $key = $row.Key
    $panel = New-Object System.Windows.Forms.Panel
    $panel.Location = [System.Drawing.Point]::new(16, $row.Y)
    $panel.Size = [System.Drawing.Size]::new(900, 64)
    $panel.Anchor = [System.Windows.Forms.AnchorStyles]::Top -bor [System.Windows.Forms.AnchorStyles]::Left -bor [System.Windows.Forms.AnchorStyles]::Right
    $panel.BackColor = $script:Colors.Panel
    $panel.BorderStyle = [System.Windows.Forms.BorderStyle]::FixedSingle

    $title = New-Label $script:CategoryInfo[$key].Title 12 7 300 24 $script:Colors.Text 10 ([System.Drawing.FontStyle]::Bold)
    $subtitle = New-Label $script:CategoryInfo[$key].Subtitle 13 32 380 20 $script:Colors.Muted 8
    $count = New-Label 'Ссылок: 0' 410 19 105 24 $script:Colors.Muted 8
    $count.Anchor = [System.Windows.Forms.AnchorStyles]::Top -bor [System.Windows.Forms.AnchorStyles]::Right

    $openButton = New-Button 'ОТКРЫТЬ' 0 13 112 36 $script:Colors.Accent [System.Drawing.Color]::White
    $openButton.Location = [System.Drawing.Point]::new(650, 13)
    $openButton.Anchor = [System.Windows.Forms.AnchorStyles]::Top -bor [System.Windows.Forms.AnchorStyles]::Right
    $openButton.Tag = $key
    $openButton.Add_Click({ param($sender, $e) Open-Category -Key ([string]$sender.Tag) })

    $checkButton = New-Button 'ПРОВЕРИТЬ TCP' 0 13 128 36 $script:Colors.PanelDark $script:Colors.Text
    $checkButton.Location = [System.Drawing.Point]::new(770, 13)
    $checkButton.Anchor = [System.Windows.Forms.AnchorStyles]::Top -bor [System.Windows.Forms.AnchorStyles]::Right
    $checkButton.Tag = $key
    $checkButton.Add_Click({ param($sender, $e) Check-Category -Key ([string]$sender.Tag) })

    $panel.Controls.Add($title)
    $panel.Controls.Add($subtitle)
    $panel.Controls.Add($count)
    $panel.Controls.Add($openButton)
    $panel.Controls.Add($checkButton)
    $systemsTab.Controls.Add($panel)
    if (-not $script:CardControls.ContainsKey($key)) { $script:CardControls[$key] = @{} }
    $script:CardControls[$key].Count = $count
}

$gridLabel = New-Label 'РЕЗУЛЬТАТЫ ПОСЛЕДНЕЙ ПРОВЕРКИ' 17 283 400 24 $script:Colors.Text 8 ([System.Drawing.FontStyle]::Bold)
$systemsTab.Controls.Add($gridLabel)

$script:StatusGrid = New-Object System.Windows.Forms.DataGridView
$script:StatusGrid.Location = [System.Drawing.Point]::new(16, 310)
$script:StatusGrid.Size = [System.Drawing.Size]::new(900, 190)
$script:StatusGrid.Anchor = [System.Windows.Forms.AnchorStyles]::Top -bor [System.Windows.Forms.AnchorStyles]::Bottom -bor [System.Windows.Forms.AnchorStyles]::Left -bor [System.Windows.Forms.AnchorStyles]::Right
$script:StatusGrid.BackgroundColor = $script:Colors.PanelDark
$script:StatusGrid.ForeColor = [System.Drawing.Color]::Black
$script:StatusGrid.GridColor = $script:Colors.Border
$script:StatusGrid.ReadOnly = $true
$script:StatusGrid.AllowUserToAddRows = $false
$script:StatusGrid.AllowUserToDeleteRows = $false
$script:StatusGrid.AllowUserToResizeRows = $false
$script:StatusGrid.RowHeadersVisible = $false
$script:StatusGrid.SelectionMode = [System.Windows.Forms.DataGridViewSelectionMode]::FullRowSelect
$script:StatusGrid.AutoSizeColumnsMode = [System.Windows.Forms.DataGridViewAutoSizeColumnsMode]::Fill
$script:StatusGrid.EnableHeadersVisualStyles = $false
$script:StatusGrid.ColumnHeadersDefaultCellStyle.BackColor = $script:Colors.Panel
$script:StatusGrid.ColumnHeadersDefaultCellStyle.ForeColor = $script:Colors.Text
$script:StatusGrid.DefaultCellStyle.SelectionBackColor = [System.Drawing.Color]::FromArgb(70, 75, 90)
$script:StatusGrid.Columns.Add('Category', 'Раздел') | Out-Null
$script:StatusGrid.Columns.Add('Host', 'Сервер') | Out-Null
$script:StatusGrid.Columns.Add('Port', 'Порт') | Out-Null
$script:StatusGrid.Columns.Add('State', 'Результат') | Out-Null
$script:StatusGrid.Columns.Add('Time', 'Время') | Out-Null
$script:StatusGrid.Columns.Add('Details', 'Примечание') | Out-Null
$systemsTab.Controls.Add($script:StatusGrid)

# ------------------------- CHECKLIST TAB ---------------------
$checkTab = New-Object System.Windows.Forms.TabPage
$checkTab.Text = 'Чек-лист смены'
$checkTab.BackColor = $script:Colors.Background
$tabs.TabPages.Add($checkTab) | Out-Null

$checkIntro = New-Label 'Отмечайте выполненные пункты. Состояние сохраняется локально для текущей даты.' 18 16 900 28 $script:Colors.Muted 9
$checkTab.Controls.Add($checkIntro)
$script:ChecklistProgressLabel = New-Label 'Выполнено: 0 из 6' 20 55 300 26 $script:Colors.Text 10 ([System.Drawing.FontStyle]::Bold)
$checkTab.Controls.Add($script:ChecklistProgressLabel)

$checkY = 100
foreach ($item in $script:ChecklistItems) {
    $checkBox = New-Object System.Windows.Forms.CheckBox
    $checkBox.Text = $item
    $checkBox.Location = [System.Drawing.Point]::new(24, $checkY)
    $checkBox.Size = [System.Drawing.Size]::new(850, 36)
    $checkBox.ForeColor = $script:Colors.Text
    $checkBox.BackColor = [System.Drawing.Color]::Transparent
    $checkBox.Font = [System.Drawing.Font]::new('Segoe UI', 9)
    $checkBox.Checked = [bool]$script:ChecklistState[$item]
    $checkBox.Tag = $item
    $checkBox.Add_CheckedChanged({
        param($sender, $e)
        $script:ChecklistState[[string]$sender.Tag] = [bool]$sender.Checked
        Save-Checklist
    })
    $checkTab.Controls.Add($checkBox)
    $script:ChecklistControls += $checkBox
    $checkY += 52
}

$resetChecklist = New-Button 'СБРОСИТЬ ЧЕК-ЛИСТ НА СЕГОДНЯ' 24 430 250 38 $script:Colors.PanelDark $script:Colors.Text
$resetChecklist.Add_Click({
    $answer = [System.Windows.Forms.MessageBox]::Show(
        'Снять все отметки чек-листа на сегодня?',
        $script:AppName,
        [System.Windows.Forms.MessageBoxButtons]::YesNo,
        [System.Windows.Forms.MessageBoxIcon]::Question
    )
    if ($answer -eq [System.Windows.Forms.DialogResult]::Yes) {
        foreach ($item in $script:ChecklistItems) { $script:ChecklistState[$item] = $false }
        foreach ($control in $script:ChecklistControls) { $control.Checked = $false }
        Save-Checklist
        Set-Status 'Чек-лист сброшен.' $script:Colors.Amber
    }
})
$checkTab.Controls.Add($resetChecklist)

# ------------------------- HANDOVER TAB ----------------------
$handoverTab = New-Object System.Windows.Forms.TabPage
$handoverTab.Text = 'Передача смены'
$handoverTab.BackColor = $script:Colors.Background
$tabs.TabPages.Add($handoverTab) | Out-Null

$handoverIntro = New-Label 'Запишите важные замечания и незакрытые вопросы. Отчёт сохранится локальным TXT-файлом.' 18 16 900 30 $script:Colors.Muted 9
$handoverTab.Controls.Add($handoverIntro)
$handoverLabel = New-Label 'ЗАМЕЧАНИЯ / НЕЗАКРЫТЫЕ ВОПРОСЫ' 20 62 600 24 $script:Colors.Text 9 ([System.Drawing.FontStyle]::Bold)
$handoverTab.Controls.Add($handoverLabel)

$script:HandoverText = New-Object System.Windows.Forms.TextBox
$script:HandoverText.Location = [System.Drawing.Point]::new(20, 94)
$script:HandoverText.Size = [System.Drawing.Size]::new(890, 320)
$script:HandoverText.Multiline = $true
$script:HandoverText.AcceptsReturn = $true
$script:HandoverText.AcceptsTab = $true
$script:HandoverText.ScrollBars = [System.Windows.Forms.ScrollBars]::Vertical
$script:HandoverText.BackColor = $script:Colors.Input
$script:HandoverText.ForeColor = $script:Colors.Text
$script:HandoverText.BorderStyle = [System.Windows.Forms.BorderStyle]::FixedSingle
$script:HandoverText.Font = [System.Drawing.Font]::new('Segoe UI', 10)
$handoverTab.Controls.Add($script:HandoverText)

$exportButton = New-Button 'СФОРМИРОВАТЬ ОТЧЁТ О ПЕРЕДАЧЕ СМЕНЫ' 20 435 330 42 $script:Colors.Accent [System.Drawing.Color]::White
$exportButton.Add_Click({ Export-HandoverReport })
$handoverTab.Controls.Add($exportButton)

# ------------------------- JOURNAL TAB -----------------------
$journalTab = New-Object System.Windows.Forms.TabPage
$journalTab.Text = 'Журнал'
$journalTab.BackColor = $script:Colors.Background
$tabs.TabPages.Add($journalTab) | Out-Null

$journalIntro = New-Label 'Локальная история открытия адресов, ручных TCP-проверок и экспорта отчётов. Хранятся только имена хостов, порты и результаты.' 18 14 900 30 $script:Colors.Muted 8
$journalTab.Controls.Add($journalIntro)

$refreshButton = New-Button 'ОБНОВИТЬ' 18 53 115 34 $script:Colors.PanelDark $script:Colors.Text
$refreshButton.Add_Click({ Refresh-Journal })
$journalTab.Controls.Add($refreshButton)

$script:JournalGrid = New-Object System.Windows.Forms.DataGridView
$script:JournalGrid.Location = [System.Drawing.Point]::new(16, 98)
$script:JournalGrid.Size = [System.Drawing.Size]::new(900, 405)
$script:JournalGrid.Anchor = [System.Windows.Forms.AnchorStyles]::Top -bor [System.Windows.Forms.AnchorStyles]::Bottom -bor [System.Windows.Forms.AnchorStyles]::Left -bor [System.Windows.Forms.AnchorStyles]::Right
$script:JournalGrid.BackgroundColor = $script:Colors.PanelDark
$script:JournalGrid.ForeColor = [System.Drawing.Color]::Black
$script:JournalGrid.GridColor = $script:Colors.Border
$script:JournalGrid.ReadOnly = $true
$script:JournalGrid.AllowUserToAddRows = $false
$script:JournalGrid.AllowUserToDeleteRows = $false
$script:JournalGrid.AllowUserToResizeRows = $false
$script:JournalGrid.RowHeadersVisible = $false
$script:JournalGrid.SelectionMode = [System.Windows.Forms.DataGridViewSelectionMode]::FullRowSelect
$script:JournalGrid.AutoSizeColumnsMode = [System.Windows.Forms.DataGridViewAutoSizeColumnsMode]::Fill
$script:JournalGrid.EnableHeadersVisualStyles = $false
$script:JournalGrid.ColumnHeadersDefaultCellStyle.BackColor = $script:Colors.Panel
$script:JournalGrid.ColumnHeadersDefaultCellStyle.ForeColor = $script:Colors.Text
$script:JournalGrid.Columns.Add('Time', 'Время') | Out-Null
$script:JournalGrid.Columns.Add('Category', 'Раздел') | Out-Null
$script:JournalGrid.Columns.Add('Host', 'Сервер') | Out-Null
$script:JournalGrid.Columns.Add('Port', 'Порт') | Out-Null
$script:JournalGrid.Columns.Add('Result', 'Событие') | Out-Null
$script:JournalGrid.Columns.Add('Details', 'Описание') | Out-Null
$journalTab.Controls.Add($script:JournalGrid)

# ------------------------- FOOTER / START --------------------
$footerPanel = New-Object System.Windows.Forms.Panel
$footerPanel.Location = [System.Drawing.Point]::new(16, 657)
$footerPanel.Size = [System.Drawing.Size]::new(952, 24)
$footerPanel.Anchor = [System.Windows.Forms.AnchorStyles]::Bottom -bor [System.Windows.Forms.AnchorStyles]::Left -bor [System.Windows.Forms.AnchorStyles]::Right
$main.Controls.Add($footerPanel)

$script:StatusLabel = New-Label 'Загрузка...' 2 0 930 22 $script:Colors.Muted 8
$footerPanel.Controls.Add($script:StatusLabel)

# Timer that paces sequential link opening for KeePass auto-type.
$script:OpenTimer = New-Object System.Windows.Forms.Timer
$script:OpenTimer.Interval = $script:OpenDelayMs
$script:OpenTimer.Add_Tick({ Open-NextQueuedUrl })

$main.Add_Shown({
    Update-Dashboard
    Refresh-Journal
})

function Update-Dashboard {
    foreach ($key in $script:CategoryKeys) {
        if ($script:CardControls.ContainsKey($key) -and $null -ne $script:CardControls[$key].Count) {
            $script:CardControls[$key].Count.Text = ('Ссылок: {0}' -f @($script:Links[$key]).Count)
        }
    }
    $total = 0
    foreach ($key in $script:CategoryKeys) { $total += @($script:Links[$key]).Count }
    Set-Status ("Готово. Настроено адресов: {0}. Проверки выполняются только вручную." -f $total) $script:Colors.Muted
}

# Preserve any existing links.json from v2.x. Checklist starts fresh by date.
try {
    Ensure-DataDirectory
    Load-Configuration
    Load-Checklist
    foreach ($control in $script:ChecklistControls) {
        $itemName = [string]$control.Tag
        $control.Checked = [bool]$script:ChecklistState[$itemName]
    }
    Update-ChecklistProgress
    Update-Dashboard
    Refresh-Journal
}
catch {
    [System.Windows.Forms.MessageBox]::Show(
        ("Ошибка при инициализации программы:`r`n{0}" -f $_.Exception.Message),
        $script:AppName,
        [System.Windows.Forms.MessageBoxButtons]::OK,
        [System.Windows.Forms.MessageBoxIcon]::Error
    ) | Out-Null
}

[void][System.Windows.Forms.Application]::Run($main)
