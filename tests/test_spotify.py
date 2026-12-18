import os
import subprocess
from types import SimpleNamespace

import pytest

from zyros.builtin_skills.spotify_play import skill as spot
from zyros.fastpath import match_command, try_fastpath
from zyros.tasks import failure


@pytest.mark.parametrize("phrase,expected", [
    ("Spotify’da Linkin Park - In the End şarkısını aç", {"query": "Linkin Park - In the End"}),
    ("Numb Spotify'da çal", {"query": "Numb"}),
    ("Play Numb on Spotify", {"query": "Numb"}),
    ("Play Numb by Linkin Park on Spotify", {"query": "Numb Linkin Park"}),
    ("Spotify'ı duraklat", {"action": "pause"}),
    ("Spotify'da ne çalıyor?", {"action": "now_playing"}),
    ("Resume Spotify", {"action": "resume"}),
    ("Spotify sonraki şarkı", {"action": "next"}),
    ("Spotify'da karıştır", {"action": "shuffle"}),
    ("Repeat on Spotify", {"action": "repeat"}),
    ("Spotify'da devam et", {"action": "resume"}),
    ("Spotify'da Numb'ı çal", {"query": "Numb"}),
    ("Spotify da Numb çal", {"query": "Numb"}),
])
def test_routing(phrase, expected):
    assert match_command(phrase)[:2] == ("skill_spotify_play", expected)


def test_search(monkeypatch):
    opened = []
    monkeypatch.setattr(os, "startfile", opened.append)
    def control(cmd, **kwargs):
        assert kwargs["env"]["ZYROS_SPOT_QUERY"] == "AC/DC"
        assert "AC/DC" not in cmd[-1]
        return SimpleNamespace(returncode=0, stdout='{"title":"Thunderstruck","artist":"AC/DC","state":"Playing"}')
    monkeypatch.setattr(subprocess, "run", control)
    assert "Thunderstruck" in spot.run("AC/DC")
    assert opened == ["spotify:search:AC%2FDC"]


def test_protocol_and_missing_app(monkeypatch):
    def missing(uri):
        raise FileNotFoundError
    monkeypatch.setattr(os, "startfile", missing)
    assert failure(spot.run("Numb"))
    opened = []
    monkeypatch.setattr(os, "startfile", opened.append)
    assert failure(spot.run("spotify:bad"))
    spot.run("https://open.spotify.com/intl-tr/track/1234567890123456789012?si=test")
    assert opened == ["spotify:track:1234567890123456789012"]


def test_no_false_success(monkeypatch):
    def broken(*args, **kwargs):
        return SimpleNamespace(returncode=1, stderr="no_session")
    monkeypatch.setattr(subprocess, "run", broken)
    for act in ("pause", "resume", "next"):
        assert failure(spot.run(action=act))
    registry = SimpleNamespace(get=lambda name: True, execute=lambda *a: "Yetenek hata verdi")
    assert try_fastpath("sonraki şarkı", registry, lambda *a: None, lambda q: False) == "Yetenek hata verdi"


def test_spotify_permission_targets_spotify(tmp_path):
    from zyros.permissions import Permissions
    policy = Permissions(tmp_path)
    tool = SimpleNamespace(name="skill_spotify_play", permission_key=None, uses_input=False)
    policy.rules = {"app:spotify": "deny"}
    assert failure(policy.check(tool, {"query": "Numb"}, lambda _: True))
    policy.rules = {"app:spotify": "ask"}
    assert failure(policy.check(tool, {"action": "resume"}, lambda _: False))


def test_verified_playback_offline():
    # Simulate stale session data followed by a real match. No live player or input.
    driver = spot._SCRIPT[spot._SCRIPT.index("$action = $env:ZYROS_SPOT_ACTION"):]
    matcher = spot._SCRIPT.split("function Find-SpotifyButton")[0]
    harness = """
$ErrorActionPreference = 'Stop'
$script:reads = 0
$manager = 'online'
$script:invoked = 0
function Find-SpotifyButton {
    $button = [pscustomobject]@{}
    $button | Add-Member ScriptMethod Invoke { $script:invoked++ }
    return $button
}
function Get-SpotifySession {return 'Spotify'}
function Read-Track($session) {
    $script:reads++
    if ($script:reads -eq 1) {return @{title='Other';artist='Band';state='Playing'}}
    if ($script:reads -eq 2) {return @{title='Numb';artist='Linkin Park';state='Paused'}}
    if ($script:invoked -ne 1) {throw 'wrong invocation count'}
    return @{title='Numb';artist='Linkin Park';state='Playing'}
}
"""
    result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", matcher + harness + driver],
                            env=dict(os.environ, ZYROS_SPOT_QUERY="Linkin Park Numb", ZYROS_SPOT_ACTION="play"),
                            capture_output=True, timeout=15)
    assert result.returncode == 0, result.stderr
    assert b'Numb' in result.stdout and b'Playing' in result.stdout


def test_windows_bridge_offline():
    # Load the actual Windows types and matcher without contacting any running app.
    prefix, tail = spot._SCRIPT.split("$manager = $null")
    script = prefix + """
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
if (!(Test-Match (Get-Words 'Sıla - Açık Deniz'))) {throw 'bad match'}
if (Test-Match (Get-Words 'Sıla - Deniz')) {throw 'partial match'}
$manager = [pscustomobject]@{}
$manager | Add-Member ScriptMethod GetSessions { @(
    [pscustomobject]@{SourceAppUserModelId='Browser.exe'},
    [pscustomobject]@{SourceAppUserModelId='SpotifyAB.SpotifyMusic_abc!Spotify'}
) }
""" + tail[tail.index("function Get-SpotifySession"):tail.index("function Read-Track")] + """
if ((Get-SpotifySession).SourceAppUserModelId -ne 'SpotifyAB.SpotifyMusic_abc!Spotify') {throw 'target'}
"""
    result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                            env=dict(os.environ, ZYROS_SPOT_QUERY="Sila Acik Deniz"), capture_output=True, timeout=15)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("action,expected", [
    ("play", "play_unconfirmed"),
    ("pause", "control_unconfirmed"),
    ("now_playing", "media_unavailable"),
])
def test_unavailable_media_service(monkeypatch, action, expected):
    # Simulate a missing Windows service without interacting with a real player.
    script = """
$ErrorActionPreference = 'Stop'
function Get-Process { [pscustomobject]@{ MainWindowHandle=1; MainWindowTitle='Spotify' } }
function Wait-Operation { throw 'offline' }
function Find-SpotifyButton {
    $button = [pscustomobject]@{}
    $button | Add-Member ScriptMethod Invoke { Write-Output 'invoked' }
    return $button
}
""" + spot._SCRIPT[spot._SCRIPT.index("$manager = $null"):].replace(
        "($managerType::RequestAsync())", "$null")
    monkeypatch.setattr(spot, "_SCRIPT", script)
    assert spot._control(action, "Numb") == "HATA: " + spot._ERRORS[expected]


def test_transport_requires_unique_visible_button():
    script = spot._SCRIPT.split("function Find-SpotifyButton")[0] + """
$ErrorActionPreference = 'Stop'
function Button($label, $hidden=$false) {
    return [pscustomobject]@{Current=@{Name=$label;IsEnabled=$true;IsOffscreen=$hidden}}
}
$buttons = @((Button 'Play Numb'),(Button 'Play' $true),(Button 'Oynat'),(Button 'Next track'),(Button 'Önceki'))
foreach ($action in 'resume','next','prev') {
    if (!(Select-TransportButton $buttons $action)) {throw 'missing control'}
}
foreach ($action in 'pause','resume') {
    try { Select-TransportButton ($buttons + (Button 'Play')) $action; throw 'unsafe' }
    catch { if ($_.Exception.Message -ne 'ambiguous_control') {throw} }
}
Write-Output 'checked'
"""
    result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                            capture_output=True, timeout=15)
    assert result.returncode == 0, result.stderr
