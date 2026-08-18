<#
    NETRA-3 local test harness.

    Brings up the command tier, three fake RTSP cameras, and the real edge
    pipeline (YOLOv8s on CPU) — no hardware needed.

        .\tools\local_test.ps1 start      # everything up
        .\tools\local_test.ps1 status     # what is running
        .\tools\local_test.ps1 logs       # follow edge pipeline logs
        .\tools\local_test.ps1 stop       # everything down
        .\tools\local_test.ps1 sim        # swap edge pipeline for the MQTT-level simulator

    Console:  http://localhost:3000       admin@netra.io / Netra2026
    API docs: http://localhost:8000/docs
#>
[CmdletBinding()]
param(
    [ValidateSet("start", "stop", "status", "logs", "sim")]
    [string]$Action = "status"
)

$ErrorActionPreference = "Stop"

$Root     = Split-Path -Parent $PSScriptRoot
$Compose  = Join-Path $Root "docker-compose.yml"
$MediaMtx = "C:\tools\mediamtx"
$Desktop  = Join-Path $env:USERPROFILE "Desktop"

# Which clip feeds which camera. Any H.264-decodable file works.
$Streams = @(
    @{ Name = "cam1"; File = Join-Path $Desktop "yolov8_pose_project\clips\person_exercise.mp4" }
    @{ Name = "cam2"; File = Join-Path $Desktop "yolo\yolov5\runs\detect\exp3\0.mp4" }
    @{ Name = "cam3"; File = Join-Path $Desktop "yolov8_pose_project\clips\person_handsup.mp4" }
)

# Everything except agentbase (needs an omnirout key) and prometheus/grafana.
$CoreServices = @("postgres", "redis", "minio", "mosquitto", "qdrant", "backend", "frontend")

function Start-Rtsp {
    if (-not (Test-Path "$MediaMtx\mediamtx.exe")) {
        throw "MediaMTX not found at $MediaMtx. Download from github.com/bluenviron/mediamtx/releases"
    }

    if (-not (Get-Process mediamtx -ErrorAction SilentlyContinue)) {
        Start-Process -FilePath "$MediaMtx\mediamtx.exe" -WorkingDirectory $MediaMtx `
            -RedirectStandardOutput "$MediaMtx\mediamtx.log" `
            -RedirectStandardError  "$MediaMtx\mediamtx.err.log" -WindowStyle Hidden
        Start-Sleep -Seconds 3
        Write-Host "  mediamtx up on rtsp://127.0.0.1:8554" -ForegroundColor Green
    } else {
        Write-Host "  mediamtx already running" -ForegroundColor DarkGray
    }

    New-Item -ItemType Directory -Force -Path "$MediaMtx\logs" | Out-Null
    foreach ($s in $Streams) {
        if (-not (Test-Path $s.File)) {
            Write-Warning "  missing clip: $($s.File) - $($s.Name) will not publish"
            continue
        }
        # -re paces at real time; -stream_loop -1 loops forever.
        $ffArgs = @(
            "-nostdin", "-loglevel", "warning", "-re", "-stream_loop", "-1", "-i", $s.File,
            "-an", "-c:v", "libx264", "-preset", "veryfast", "-tune", "zerolatency",
            "-pix_fmt", "yuv420p", "-g", "30",
            "-f", "rtsp", "-rtsp_transport", "tcp", "rtsp://127.0.0.1:8554/$($s.Name)"
        )
        Start-Process -FilePath "ffmpeg" -ArgumentList $ffArgs -WindowStyle Hidden `
            -RedirectStandardError "$MediaMtx\logs\$($s.Name).log"
        Write-Host "  $($s.Name) <- $(Split-Path $s.File -Leaf)" -ForegroundColor Green
    }
    Start-Sleep -Seconds 5
}

function Start-Edge {
    docker rm -f netra-edge 2>$null | Out-Null

    # OPENCV_FFMPEG_CAPTURE_OPTIONS is load-bearing. Without it OpenCV
    # negotiates RTP over UDP, which Docker's NAT will not route inbound to a
    # container: the RTSP handshake succeeds, then every read() returns empty
    # and the pipeline reconnect-loops forever.
    docker run -d --name netra-edge --network netra_default `
        --add-host host.docker.internal:host-gateway `
        -e "OPENCV_FFMPEG_CAPTURE_OPTIONS=rtsp_transport;tcp" `
        -v "$Root\edge:/edge" `
        -v "$Root\infra\certs:/certs:ro" `
        netra-edge:cpu | Out-Null
    Write-Host "  netra-edge started (YOLOv8s, CPU)" -ForegroundColor Green
}

switch ($Action) {

    "start" {
        Write-Host "`n[1/3] command tier" -ForegroundColor Cyan
        docker compose -f $Compose up -d @CoreServices
        Write-Host "`n[2/3] fake RTSP cameras" -ForegroundColor Cyan
        Start-Rtsp
        Write-Host "`n[3/3] edge pipeline" -ForegroundColor Cyan
        Start-Edge
        Write-Host "`nConsole: http://localhost:3000  (admin@netra.io / Netra2026)" -ForegroundColor Yellow
        Write-Host "Zone cards stay 'No data' for ~30s while the first metrics land.`n"
    }

    "sim" {
        # MQTT-level simulator: fakes what the edge and STM32 would publish.
        # Proves the command tier works; exercises no camera and no CV code.
        Write-Host "swapping edge pipeline for MQTT simulator" -ForegroundColor Cyan
        docker rm -f netra-edge 2>$null | Out-Null
        docker rm -f netra-sim  2>$null | Out-Null
        docker run -d --name netra-sim --network netra_default `
            -v "$Root\edge:/edge:ro" -w /edge python:3.12-slim `
            sh -c "pip install --quiet --no-cache-dir aiomqtt==2.3.0 orjson==3.10.13 && exec python -m netra_edge.simulator --host mosquitto --port 1883 --username netra_edge --password netra_local_mqtt_pw" | Out-Null
        Write-Host "  netra-sim started (240s scenario loop)" -ForegroundColor Green
    }

    "stop" {
        Write-Host "stopping edge + simulator" -ForegroundColor Cyan
        docker rm -f netra-edge 2>$null | Out-Null
        docker rm -f netra-sim  2>$null | Out-Null
        Write-Host "stopping ffmpeg + mediamtx" -ForegroundColor Cyan
        Get-Process ffmpeg, mediamtx -ErrorAction SilentlyContinue | Stop-Process -Force
        Write-Host "stopping command tier" -ForegroundColor Cyan
        docker compose -f $Compose stop
        Write-Host "done. 'start' brings it all back; data in the pg volume persists.`n"
    }

    "logs" { docker logs -f netra-edge }

    "status" {
        Write-Host "`n=== containers ===" -ForegroundColor Cyan
        docker compose -f $Compose ps --format "table {{.Service}}\t{{.Status}}"
        docker ps --filter "name=netra-edge" --filter "name=netra-sim" --format "table {{.Names}}\t{{.Status}}"

        Write-Host "`n=== host processes ===" -ForegroundColor Cyan
        $procs = Get-Process mediamtx, ffmpeg -ErrorAction SilentlyContinue
        if ($procs) {
            # Chocolatey installs shim exes, so each stream shows as a shim + child pair.
            $procs | Group-Object Name |
                ForEach-Object { "  {0}: {1} process(es)" -f $_.Name, $_.Count }
        } else {
            Write-Host "  none running" -ForegroundColor DarkGray
        }

        Write-Host "`n=== live zones ===" -ForegroundColor Cyan
        try {
            $body = '{"email":"admin@netra.io","password":"Netra2026"}'
            $auth = Invoke-RestMethod -Method Post -Uri "http://localhost:8000/api/v1/auth/login" `
                -ContentType "application/json" -Body $body -TimeoutSec 5
            $hdr = @{ Authorization = "Bearer $($auth.access_token)" }
            # No @() wrapper here: PS 5.1 emits a JSON array as ONE pipeline
            # item, so @(...) would nest it and every property read back
            # System.Object[]. Plain assignment keeps it a flat Object[].
            $zones = Invoke-RestMethod -Uri "http://localhost:8000/api/v1/zones/live" -Headers $hdr -TimeoutSec 5
            foreach ($z in $zones) {
                "  {0,-14} {1,-8} heads={2,-4} density={3,-8} speed={4}" -f `
                    $z.code, $z.status, $z.head_count, $z.density, $z.mean_speed
            }
            Write-Host "status 'stale' = no metrics in the last 30s (nothing is publishing)." -ForegroundColor DarkGray
        } catch {
            Write-Host "  backend not reachable on :8000" -ForegroundColor DarkGray
        }
    }
}
