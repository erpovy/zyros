"""Spotify desktop only. Never send global media keys or click guessed coordinates."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import quote

# Use Windows PowerShell's built-in WinRT bridge. Queries are data, never command text.
_SCRIPT = r"""
function Get-Words([string]$text) {
    $text = $text.ToLowerInvariant().Replace('ı','i').Replace('İ','i').Normalize([Text.NormalizationForm]::FormD)
    return (($text -replace '\p{Mn}', '') -split '[^\p{L}\p{Nd}]+' | Where-Object { $_ })
}
function Test-Match($words) {
    if (!$terms) {return $false}
    foreach ($term in $terms) { if ($words -notcontains $term) { return $false } }
    return $true
}
$terms = Get-Words $env:ZYROS_SPOT_QUERY
function Select-TransportButton($buttons, $action) {
    $labels = @{
        pause = '^(Pause|Duraklat)$'
        resume = '^(Play|Oynat|Çal)$'
        next = '^(Next|Next track|Sonraki|Sonraki şarkı|Sonraki parça)$'
        prev = '^(Previous|Previous track|Önceki|Önceki şarkı|Önceki parça)$'
    }
    if (!$labels.ContainsKey($action)) { throw 'media_unavailable' }
    $found = @($buttons | Where-Object {
        $_.Current.IsEnabled -and !$_.Current.IsOffscreen -and
        $_.Current.Name.Trim() -match $labels[$action]
    })
    if ($found.Count -ne 1) {throw 'ambiguous_control'}
    return $found[0]
}
function Find-SpotifyButton {
    Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
    $element = [System.Windows.Automation.AutomationElement]
    $scope = [System.Windows.Automation.TreeScope]::Descendants
    $button = [System.Windows.Automation.ControlType]::Button
    $filter = [System.Windows.Automation.PropertyCondition]::new($element::ControlTypeProperty, $button)
    $clock = [Diagnostics.Stopwatch]::StartNew()
    $seen = $false
    $kind = $env:ZYROS_SPOT_KIND
    do {
        $process = Get-Process -Name Spotify -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne [IntPtr]::Zero } | Select-Object -First 1
        if ($process) {
            $seen = $true
            try {
                $root = $element::FromHandle($process.MainWindowHandle)
                if ($root.Current.ProcessId -ne $process.Id) { throw 'no_window' }
                $buttons = $root.FindAll($scope, $filter)
                if ($env:ZYROS_SPOT_ACTION -in 'pause','resume','next','prev') {
                    $control = Select-TransportButton $buttons $env:ZYROS_SPOT_ACTION
                    return $control.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern)
                }
                foreach ($item in $buttons) {
                    $name = $item.Current.Name.Trim()
                    if (!$item.Current.IsEnabled -or $item.Current.IsOffscreen) {continue}
                    if ($env:ZYROS_SPOT_ACTION -eq 'like') {
                        if ($name -notmatch '^(Add to Liked Songs|Beğenilen Şarkılar.a ekle|Beğenilen Şarkılara ekle)$') {continue}
                    } else {
                        if ($name -notmatch '^(play|oynat|çal)\b|\s(çal|oynat)$') {continue}
                        if ($name -match '^(play|oynat|çal)$') {continue}
                        $label = $name -replace '^(play|oynat|çal)\s+|\s+(çal|oynat)$',''
                        if ($kind -eq 'track' -and $label -match '^(playlist|album|artist|podcast|çalma listesi|albüm|sanatçı)\b') {continue}
                        $words = Get-Words $label
                        if (!(Test-Match $words)) {
                            # The artist may be a separate label in the same result row.
                            if (!($words | Where-Object { $terms -contains $_ })) {continue}
                            $row = [System.Windows.Automation.TreeWalker]::ControlViewWalker.GetParent($item)
                            if (!$row -or $row.Current.BoundingRectangle.Height -gt 150) {continue}
                            if (!(Test-Match (Get-Words ($label + ' ' + $row.Current.Name)))) {continue}
                        }
                    }
                    $pattern = $item.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern)
                    if ($pattern) {return $pattern}
                }
            } catch [System.Windows.Automation.ElementNotAvailableException] {}
              catch [InvalidOperationException] {}
        }
        Start-Sleep -Milliseconds 350
    } while ($clock.ElapsedMilliseconds -lt 12000)
    if (!$seen) {throw 'no_window'}
    throw 'no_result'
}
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$managerType = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager,Windows.Media.Control,ContentType=WindowsRuntime]
$propsType = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties,Windows.Media.Control,ContentType=WindowsRuntime]
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1
function Wait-Operation($operation, $type) {
    $task = $asTask.MakeGenericMethod($type).Invoke($null, @($operation))
    if (!$task.Wait(2500)) { throw 'timeout' }
    return $task.Result
}
$manager = $null
try {
    $manager = Wait-Operation ($managerType::RequestAsync()) $managerType
} catch {
    if ($env:ZYROS_SPOT_ACTION -eq 'now_playing') {
        $players = @(Get-Process -Name Spotify -ErrorAction SilentlyContinue)
        if (!$players.Count) { throw 'spotify_closed' }
        $titles = @($players | Where-Object { $_.MainWindowHandle -ne 0 } |
            Select-Object -ExpandProperty MainWindowTitle -Unique |
            Where-Object { $_ -match '^.+ - .+$' -and $_ -notmatch '^Spotify( Free| Premium)? - ' })
        if ($titles.Count -eq 1) {
            @{title=$titles[0]; artist=''; state='WindowTitle'} | ConvertTo-Json -Compress
            return
        }
    }
    if ($env:ZYROS_SPOT_ACTION -notin 'play','pause','resume','next','prev') { throw 'media_unavailable' }
}
function Get-SpotifySession {
    $manager.GetSessions() | Where-Object {
        $_.SourceAppUserModelId -match '^(Spotify(\.exe)?|SpotifyAB\.SpotifyMusic_[\w]+!Spotify)$'
    } | Select-Object -First 1
}
function Read-Track($session) {
    $media = Wait-Operation ($session.TryGetMediaPropertiesAsync()) $propsType
    return @{title=$media.Title; artist=$media.Artist; state=$session.GetPlaybackInfo().PlaybackStatus.ToString()}
}
$action = $env:ZYROS_SPOT_ACTION
if ($action -eq 'play') {
    $target = Find-SpotifyButton
    $target.Invoke()
    if (!$manager) { throw 'play_unconfirmed' }

    $clock = [Diagnostics.Stopwatch]::StartNew()
    do {
        $session = Get-SpotifySession
        if ($session) {
            $current = Read-Track $session
            if ($current.state -eq 'Playing' -and $current.title) {
                $words = Get-Words ($current.title + ' ' + $current.artist)
                if (Test-Match $words) { $current | ConvertTo-Json -Compress; return }
            }
        }
        Start-Sleep -Milliseconds 300
    } while ($clock.ElapsedMilliseconds -lt 6500)
    throw 'unverified'
}
$session = if ($manager) { Get-SpotifySession }
if (!$session -and $action -in 'pause','resume','next','prev') {
    $target = Find-SpotifyButton
    $target.Invoke()
    throw 'control_unconfirmed'
}
if (!$session -and $action -eq 'now_playing' -and !(Get-Process -Name Spotify -ErrorAction SilentlyContinue)) {
    throw 'spotify_closed'
}
if (!$session) { throw 'no_session' }
$old = Read-Track $session
switch ($action) {
    'now_playing' { $old | ConvertTo-Json -Compress; return }
    'pause' { if ($old.state -eq 'Paused') { $old | ConvertTo-Json -Compress; return }; $op = $session.TryPauseAsync() }
    'resume' { if ($old.state -eq 'Playing') { $old | ConvertTo-Json -Compress; return }; $op = $session.TryPlayAsync() }
    'next' { $op = $session.TrySkipNextAsync() }
    'prev' { $op = $session.TrySkipPreviousAsync() }
    'like' { if (!$old.title) {throw 'no_session'}; $target = Find-SpotifyButton; $target.Invoke(); $old | ConvertTo-Json -Compress; return }
    'shuffle' { $before = $session.GetPlaybackInfo().IsShuffleActive; if ($null -eq $before) { throw 'unsupported' }; $op = $session.TryChangeShuffleActiveAsync(!$before) }
    'repeat' {
        $before = $session.GetPlaybackInfo().AutoRepeatMode
        if ($null -eq $before) { throw 'unsupported' }
        $mode = [Windows.Media.MediaPlaybackAutoRepeatMode,Windows.Media,ContentType=WindowsRuntime]
        $next = switch ($before.ToString()) { 'None' {$mode::List} 'List' {$mode::Track} default {$mode::None} }
        $op = $session.TryChangeAutoRepeatModeAsync($next)
    }
    default { throw 'unsupported' }
}
if (!(Wait-Operation $op ([bool]))) { throw 'unsupported' }
for ($i=0; $i -lt 16; $i++) {
    Start-Sleep -Milliseconds 250
    $current = Read-Track $session
    $ok = switch ($action) {
        'pause' { $current.state -eq 'Paused' }
        'resume' { $current.state -eq 'Playing' }
        'shuffle' { $session.GetPlaybackInfo().IsShuffleActive -eq (!$before) }
        'repeat' { $session.GetPlaybackInfo().AutoRepeatMode -eq $next }
        default { $current.title -and ($current.title -ne $old.title -or $current.artist -ne $old.artist) }
    }
    if ($ok) { $current | ConvertTo-Json -Compress; return }
}
throw 'unverified'
"""

_LINK = re.compile(
    r"(?:https?://open\.spotify\.com/(?:intl-[a-z-]+/)?|spotify:)"
    r"(track|album|playlist|artist|episode|show)[:/]([a-z0-9]{22})(?:[?#].*)?", re.I)
_ERRORS = {
    "ambiguous_control": "Spotify'da tek bir uygun denetim bulunamadı. İşlem yapılmadı.",
    "control_unconfirmed": "Spotify düğmesine basıldı. Medya oturumu olmadığı için sonuç doğrulanamadı. Tekrarlamadan önce Spotify'ı kontrol edin.",
    "spotify_closed": "Spotify masaüstü uygulaması açık değil. Spotify uygulamasını açın.",
    "media_unavailable": "Windows medya hizmetine erişilemedi. Spotify denetimi başlatılamadı.",
    "play_unconfirmed": "Spotify'da eşleşen oynat düğmesine basıldı ancak Windows medya hizmeti kullanılamadığı için oynatma doğrulanamadı.",
    "no_session": "Spotify medya oturumu yok. Masaüstü uygulamasında bir parça açın.",
    "no_window": "Spotify masaüstü penceresi bulunamadı. Uygulamayı açıp oturum açın.",
    "no_result": "Arama açıldı ancak eşleşen oynatma düğmesi bulunamadı. Parça ve sanatçı adını kontrol edin.",
    "unsupported": "Spotify bu işlemi Windows medya oturumunda desteklemiyor.",
    "unverified": "Komut gönderildi ancak istenen sonuç doğrulanamadı. Spotify'ı kontrol edin.",
}


def _control(action, query, kind="all"):
    shell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    try:
        result = subprocess.run(
            [str(shell), "-NoProfile", "-NonInteractive", "-Command", _SCRIPT],
            env=dict(os.environ, ZYROS_SPOT_ACTION=action, ZYROS_SPOT_QUERY=query, ZYROS_SPOT_KIND=kind),
            capture_output=True, encoding="utf-8", errors="replace", timeout=26,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        return "HATA: Spotify yanıt vermedi. İşlem tekrarlanmadı."
    except OSError:
        return "HATA: Windows medya denetimi başlatılamadı."
    if result.returncode:
        for code, message in _ERRORS.items():
            if code in result.stderr:
                return "HATA: " + message
        return "HATA: Spotify erişilebilirlik veya Windows medya denetimi kullanılamıyor."
    try:
        info = json.loads(result.stdout.lstrip("\ufeff"))
        track = " — ".join(filter(None, (info["artist"], info["title"])))
        state = info["state"]
    except (ValueError, KeyError, TypeError):
        return "HATA: Spotify yanıtı okunamadı."
    if action == "now_playing" and state == "WindowTitle":
        return f"Spotify pencere başlığı · {track} · Oynatma durumu doğrulanamadı."
    if action == "like":
        return "Spotify'a beğenme isteği gönderildi. Kütüphane durumu doğrulanamadı."
    if action == "play" and (not track or state != "Playing"):
        return "HATA: Spotify oynatması doğrulanamadı."
    label = {"Playing": "Çalıyor", "Paused": "Duraklatıldı"}.get(state, state)
    prefix = {"shuffle": "Karıştırma değiştirildi. ", "repeat": "Tekrar modu değiştirildi. "}.get(action, "")
    return f"Spotify · {prefix}{label} · {track}"


def run(query: str = "", action: str = "play", kind: str = "all") -> str:
    act = (action or "play").strip().lower()
    if act in {"pause", "resume", "next", "prev", "now_playing", "shuffle", "repeat", "like"}:
        return _control(act, "")
    if act not in {"play", "open_uri"}:
        return "HATA: Geçersiz Spotify işlemi."
    q = (query or "").strip()
    if not q or len(q) > 512 or "\0" in q:
        return "HATA: Şarkı veya sanatçı adı gerekli (en fazla 512 karakter)."
    link = _LINK.fullmatch(q)
    if link:
        uri = f"spotify:{link[1].lower()}:{link[2]}"
    elif act == "open_uri" or q.lower().startswith(("spotify:", "http:", "https:")):
        return "HATA: Geçersiz Spotify bağlantısı."
    else:
        uri = "spotify:search:" + quote(q, safe="")
    try:
        os.startfile(uri)
    except OSError:
        return "HATA: Spotify bağlantısı açılamadı. Spotify masaüstü uygulamasını ve spotify: protokolünü kontrol edin."
    if link:
        return "Spotify bağlantısı açıldı. Otomatik oynatma doğrulanamadı."
    return _control("play", q, (kind or "all").strip().lower())
