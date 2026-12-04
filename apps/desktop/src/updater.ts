/*
Copyright 2016-2024 New Vector Ltd.
Copyright 2026 Setka Matrix

SPDX-License-Identifier: AGPL-3.0-only OR GPL-3.0-only OR LicenseRef-Element-Commercial
Please see LICENSE files in the repository root for full details.
*/

import { app, BrowserWindow, dialog, ipcMain, shell } from "electron";
import { spawn } from "node:child_process";
import fs from "node:fs";
import fsp from "node:fs/promises";
import path, { dirname } from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = dirname(fileURLToPath(import.meta.url));

export const DEFAULT_UPDATE_JSON_URL = "https://setka-matrix.ru/desktop/latest.json";

const UPDATE_POLL_INTERVAL_MS = 60 * 60 * 1000;
const STARTUP_CHECK_TIMEOUT_MS = 6_000;
const BACKGROUND_CHECK_TIMEOUT_MS = 10_000;

export interface UpdateManifest {
    version: string;
    url?: string;
    notes?: string;
    platforms?: Record<string, { url?: string }>;
}

let activeUpdateUrl: string | undefined;
let cachedGifDataUrl: string | undefined;
let isUpdating = false;
let splashWindow: BrowserWindow | null = null;
let pollTimer: NodeJS.Timeout | null = null;
let lastPromptedVersion: string | undefined;

export function getUpdateFeedUrl(): string {
    return activeUpdateUrl ?? DEFAULT_UPDATE_JSON_URL;
}

function normalizeManifestUrl(rawUrl: string): string {
    const trimmed = rawUrl.trim();
    if (trimmed.endsWith(".json")) {
        return trimmed;
    }
    return trimmed.endsWith("/") ? `${trimmed}latest.json` : `${trimmed}/latest.json`;
}

export function compareVersions(a: string, b: string): number {
    const parse = (v: string): number[] =>
        v
            .trim()
            .replace(/^v/i, "")
            .split("-")[0]
            .split(".")
            .map((part) => {
                const n = Number.parseInt(part, 10);
                return Number.isFinite(n) ? n : 0;
            });

    const pa = parse(a);
    const pb = parse(b);
    const len = Math.max(pa.length, pb.length);
    for (let i = 0; i < len; i++) {
        const na = pa[i] ?? 0;
        const nb = pb[i] ?? 0;
        if (na > nb) return 1;
        if (na < nb) return -1;
    }
    return 0;
}

function resolveDownloadUrl(manifest: UpdateManifest): string | undefined {
    const platformArchKey = `${process.platform}-${process.arch}`;
    const candidate =
        manifest.platforms?.[platformArchKey]?.url ?? manifest.platforms?.[process.platform]?.url ?? manifest.url;
    if (!candidate) return undefined;

    try {
        const parsed = new URL(candidate);
        if (parsed.protocol === "https:" || parsed.protocol === "http:") {
            return parsed.href;
        }
    } catch {
        // invalid URL
    }
    return undefined;
}

function ipcChannelSendUpdateStatus(status: boolean | string): void {
    global.mainWindow?.webContents.send("check_updates", status);
}

async function loadIntroGifDataUrl(asarPath?: string): Promise<string | undefined> {
    if (cachedGifDataUrl) return cachedGifDataUrl;
    if (!asarPath) return undefined;
    try {
        const gifPath = path.join(asarPath, "themes", "setka", "img", "cetka_matrix_intro.gif");
        const buf = await fsp.readFile(gifPath);
        cachedGifDataUrl = `data:image/gif;base64,${buf.toString("base64")}`;
        return cachedGifDataUrl;
    } catch {
        return undefined;
    }
}

function buildSplashHtml(gifDataUrl: string | undefined, initialStatus: string): string {
    const mediaBlock = gifDataUrl
        ? `<img class="intro-gif" src="${gifDataUrl}" alt="Setka" />`
        : `<div class="fallback-spinner"></div>`;

    return `<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8" />
<style>
  * { box-sizing: border-box; user-select: none; }
  html, body {
    margin: 0;
    width: 100%;
    height: 100%;
    background: #0b0d12;
    color: #eef1f7;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    overflow: hidden;
  }
  .card {
    width: 100%;
    height: 100%;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    padding: 24px;
    border: 1px solid rgba(255,255,255,0.08);
    border-radius: 14px;
    background: radial-gradient(circle at top, rgba(79,124,255,0.12), transparent 65%), #0b0d12;
    -webkit-app-region: drag;
  }
  .intro-gif {
    width: 148px;
    height: 148px;
    object-fit: contain;
    margin-bottom: 18px;
    border-radius: 16px;
  }
  .fallback-spinner {
    width: 56px;
    height: 56px;
    border: 3px solid rgba(255,255,255,0.12);
    border-top-color: #4f7cff;
    border-radius: 50%;
    margin-bottom: 24px;
    animation: spin 0.9s linear infinite;
  }
  @keyframes spin { to { transform: rotate(360deg); } }
  .title { font-size: 16px; font-weight: 600; margin-bottom: 6px; letter-spacing: 0.2px; }
  .subtitle { font-size: 12px; color: #9aa4b8; margin-bottom: 16px; text-align: center; }
  .bar-wrap {
    width: 100%;
    max-width: 240px;
    display: none;
    flex-direction: column;
    gap: 6px;
  }
  .bar-wrap.visible { display: flex; }
  .bar-bg {
    width: 100%;
    height: 6px;
    background: rgba(255,255,255,0.1);
    border-radius: 999px;
    overflow: hidden;
  }
  .bar-fill {
    width: 0%;
    height: 100%;
    background: linear-gradient(90deg, #4f7cff, #0dbd8b);
    border-radius: 999px;
    transition: width 120ms ease-out;
  }
  .pct { font-size: 11px; color: #9aa4b8; text-align: right; }
  .error-text {
    display: none;
    font-size: 11px;
    color: #ff7b89;
    text-align: center;
    margin-bottom: 12px;
    word-break: break-word;
    max-width: 260px;
  }
  .error-text.visible { display: block; }
  .actions {
    display: none;
    gap: 8px;
    margin-top: 4px;
    -webkit-app-region: no-drag;
  }
  .actions.visible { display: flex; }
  .btn {
    border: none;
    border-radius: 8px;
    padding: 7px 12px;
    font-size: 12px;
    font-weight: 500;
    cursor: pointer;
    color: #eef1f7;
    background: rgba(255,255,255,0.12);
  }
  .btn:hover { background: rgba(255,255,255,0.2); }
  .btn-primary { background: #4f7cff; color: #fff; }
  .btn-primary:hover { background: #3e6cf0; }
</style>
</head>
<body>
  <div class="card">
    ${mediaBlock}
    <div class="title">Setka</div>
    <div class="subtitle" id="status">${initialStatus}</div>
    <div class="error-text" id="error"></div>
    <div class="bar-wrap" id="bar-wrap">
      <div class="bar-bg"><div class="bar-fill" id="bar"></div></div>
      <div class="pct" id="pct">0%</div>
    </div>
    <div class="actions" id="actions">
      <button class="btn btn-primary" id="retryBtn" type="button">Повторить</button>
      <button class="btn" id="continueBtn" type="button">Продолжить вход</button>
    </div>
  </div>
  <script>
    document.getElementById("retryBtn").addEventListener("click", () => {
      window.electron?.send("updater_retry");
    });
    document.getElementById("continueBtn").addEventListener("click", () => {
      window.electron?.send("updater_continue");
    });
  </script>
</body>
</html>`;
}

async function showSplashWindow(initialStatus: string, asarPath?: string): Promise<void> {
    if (splashWindow && !splashWindow.isDestroyed()) {
        return;
    }
    const gifDataUrl = await loadIntroGifDataUrl(asarPath);
    const preloadScript = path.normalize(`${__dirname}/preload.cjs`);
    splashWindow = new BrowserWindow({
        width: 340,
        height: 360,
        resizable: false,
        maximizable: false,
        minimizable: false,
        frame: false,
        center: true,
        show: true,
        backgroundColor: "#0b0d12",
        icon: global.trayConfig?.icon_path,
        webPreferences: {
            preload: preloadScript,
            nodeIntegration: false,
            contextIsolation: true,
            sandbox: true,
        },
    });
    splashWindow.on("closed", () => {
        splashWindow = null;
    });
    const html = buildSplashHtml(gifDataUrl, initialStatus);
    await splashWindow.loadURL(`data:text/html;charset=utf-8,${encodeURIComponent(html)}`);
}

function updateSplashUi(status: string, percent?: number, errorDetail?: string): void {
    if (!splashWindow || splashWindow.isDestroyed()) return;
    const showBar = typeof percent === "number";
    const showError = typeof errorDetail === "string" && errorDetail.length > 0;
    const clamped = showBar ? Math.max(0, Math.min(100, Math.round(percent))) : 0;
    const script =
        `document.getElementById('status').textContent = ${JSON.stringify(status)};` +
        `document.getElementById('bar-wrap').classList.toggle('visible', ${showBar});` +
        `document.getElementById('error').classList.toggle('visible', ${showError});` +
        `document.getElementById('error').textContent = ${JSON.stringify(errorDetail ?? "")};` +
        `document.getElementById('actions').classList.toggle('visible', ${showError});` +
        (showBar
            ? `document.getElementById('bar').style.width = '${clamped}%';` +
              `document.getElementById('pct').textContent = '${clamped}%';`
            : "");
    void splashWindow.webContents.executeJavaScript(script).catch(() => {});
}

function waitForStartupErrorAction(): Promise<"retry" | "continue"> {
    return new Promise((resolve) => {
        const cleanup = (): void => {
            ipcMain.removeListener("updater_retry", onRetry);
            ipcMain.removeListener("updater_continue", onContinue);
            splashWindow?.removeListener("closed", onClose);
        };
        const onRetry = (): void => {
            cleanup();
            resolve("retry");
        };
        const onContinue = (): void => {
            cleanup();
            resolve("continue");
        };
        const onClose = (): void => {
            cleanup();
            resolve("continue");
        };
        ipcMain.once("updater_retry", onRetry);
        ipcMain.once("updater_continue", onContinue);
        splashWindow?.once("closed", onClose);
    });
}

export function closeSplashWindow(): void {
    if (splashWindow && !splashWindow.isDestroyed()) {
        splashWindow.close();
    }
    splashWindow = null;
}

async function downloadInstaller(downloadUrl: string, version: string): Promise<string> {
    const parsed = new URL(downloadUrl);
    const rawName = path.basename(parsed.pathname) || `Setka-Update-${version}.exe`;
    const safeName = rawName.replace(/[^a-zA-Z0-9._-]/g, "_");
    const targetPath = path.join(app.getPath("temp"), `setka-update-${version}-${safeName}`);

    const res = await fetch(downloadUrl, { cache: "no-store" });
    if (!res.ok || !res.body) {
        throw new Error(`Failed to download update: HTTP ${res.status}`);
    }

    const totalBytes = Number(res.headers.get("content-length") ?? 0);
    let receivedBytes = 0;

    const fileStream = fs.createWriteStream(targetPath);
    const reader = res.body.getReader();

    try {
        while (true) {
            const { done, value } = await reader.read();
            if (done) break;
            if (value) {
                receivedBytes += value.byteLength;
                await new Promise<void>((resolve, reject) => {
                    fileStream.write(value, (err) => (err ? reject(err) : resolve()));
                });
                if (totalBytes > 0) {
                    updateSplashUi(`Загрузка обновления v${version}...`, (receivedBytes / totalBytes) * 100);
                }
            }
        }
        await new Promise<void>((resolve, reject) => {
            fileStream.end((err?: Error | null) => (err ? reject(err) : resolve()));
        });
    } catch (err) {
        fileStream.destroy();
        await fsp.unlink(targetPath).catch(() => {});
        throw err;
    }

    return targetPath;
}

async function launchInstallerAndQuit(installerPath: string): Promise<void> {
    updateSplashUi("Установка обновления...", 100);

    if (process.platform === "win32") {
        const exePath = app.getPath("exe");
        const scriptPath = path.join(app.getPath("temp"), "setka-apply-update.ps1");
        const escapePs = (s: string): string => s.replace(/'/g, "''");
        const isMsi = installerPath.toLowerCase().endsWith(".msi");
        const installLine = isMsi
            ? `Start-Process -FilePath 'msiexec.exe' -ArgumentList '/i','${escapePs(installerPath)}','/passive' -Wait`
            : `Start-Process -FilePath '${escapePs(installerPath)}' -ArgumentList '/S' -Wait`;

        const psScript = [
            "Start-Sleep -Seconds 2",
            installLine,
            `Start-Process -FilePath '${escapePs(exePath)}'`,
            `Remove-Item -LiteralPath '${escapePs(scriptPath)}' -Force -ErrorAction SilentlyContinue`,
        ].join("\r\n");

        await fsp.writeFile(scriptPath, psScript, "utf8");
        spawn("powershell.exe", ["-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", scriptPath], {
            detached: true,
            stdio: "ignore",
            windowsHide: true,
        }).unref();
    } else {
        await shell.openPath(installerPath);
    }

    global.appQuitting = true;
    app.quit();
    setTimeout(() => app.exit(0), 500);
}

async function fetchManifest(timeoutMs: number): Promise<UpdateManifest> {
    const feedUrl = getUpdateFeedUrl();
    const res = await fetch(feedUrl, {
        cache: "no-store",
        signal: AbortSignal.timeout(timeoutMs),
    });
    if (!res.ok) {
        throw new Error(`Update check failed with HTTP ${res.status}`);
    }
    const manifest = (await res.json()) as UpdateManifest;
    if (!manifest || typeof manifest.version !== "string") {
        throw new Error("Invalid update manifest: missing version");
    }
    return manifest;
}

async function performInstallFlow(manifest: UpdateManifest, downloadUrl: string): Promise<void> {
    await showSplashWindow(`Загрузка обновления v${manifest.version}...`);
    updateSplashUi(`Загрузка обновления v${manifest.version}...`, 0);
    const installerPath = await downloadInstaller(downloadUrl, manifest.version);
    await launchInstallerAndQuit(installerPath);
}

/**
 * Runs on app startup before creating the main window:
 * shows splash with the web intro GIF, checks for updates, and installs if a newer version exists.
 * Returns true if the app is quitting to install an update.
 */
export async function runStartupUpdater(updateBaseUrl: string, asarPath: string): Promise<boolean> {
    activeUpdateUrl = normalizeManifestUrl(updateBaseUrl);
    console.log(`[Updater] Startup check with URL: ${activeUpdateUrl}`);

    await showSplashWindow("Проверка обновлений...", asarPath);

    while (true) {
        updateSplashUi("Проверка обновлений...");
        try {
            const manifest = await fetchManifest(STARTUP_CHECK_TIMEOUT_MS);
            const currentVersion = app.getVersion();

            if (compareVersions(manifest.version, currentVersion) > 0) {
                const downloadUrl = resolveDownloadUrl(manifest);
                if (!downloadUrl) {
                    throw new Error(`Нет ссылки для ${process.platform}-${process.arch}`);
                }
                if (app.isPackaged) {
                    isUpdating = true;
                    await performInstallFlow(manifest, downloadUrl);
                    return true;
                }
                console.info(`[Updater] New version ${manifest.version} found (unpackaged dev mode)`);
            }
            break;
        } catch (err) {
            isUpdating = false;
            const message = err instanceof Error ? err.message : String(err);
            console.warn(`[Updater] Startup update error: ${message}`);
            updateSplashUi("Ошибка обновления", undefined, message);
            const action = await waitForStartupErrorAction();
            if (action === "continue") {
                break;
            }
        }
    }

    updateSplashUi("Запуск Setka...");
    startBackgroundPolling();
    return false;
}

export function startBackgroundPolling(): void {
    if (pollTimer) {
        clearInterval(pollTimer);
    }
    pollTimer = setInterval(() => {
        void checkForUpdatesInBackground(false);
    }, UPDATE_POLL_INTERVAL_MS);
}

/**
 * Checks for updates while the main window is running.
 * If an update is available, prompts the user to update now or later.
 */
export async function checkForUpdatesInBackground(manual = false): Promise<void> {
    if (isUpdating) return;
    isUpdating = true;

    try {
        const manifest = await fetchManifest(BACKGROUND_CHECK_TIMEOUT_MS);
        const currentVersion = app.getVersion();

        if (compareVersions(manifest.version, currentVersion) <= 0) {
            ipcChannelSendUpdateStatus(false);
            if (manual && global.mainWindow && !global.mainWindow.isDestroyed()) {
                void dialog.showMessageBox(global.mainWindow, {
                    type: "info",
                    title: "Обновления Setka",
                    message: `У вас установлена последняя версия (v${currentVersion}).`,
                    buttons: ["ОК"],
                });
            }
            return;
        }

        const downloadUrl = resolveDownloadUrl(manifest);
        if (!downloadUrl) {
            throw new Error(`No download URL for platform ${process.platform}-${process.arch}`);
        }

        ipcChannelSendUpdateStatus(true);

        if (!app.isPackaged) {
            console.info(`[Updater] New version ${manifest.version} available (dev mode, skipping install)`);
            return;
        }

        if (!manual && lastPromptedVersion === manifest.version) {
            return;
        }
        lastPromptedVersion = manifest.version;

        const parent = global.mainWindow && !global.mainWindow.isDestroyed() ? global.mainWindow : undefined;
        const detail = manifest.notes
            ? `${manifest.notes}\n\nОбновить приложение до последней версии?`
            : "Обновить приложение до последней версии сейчас?";

        const { response } = await (parent
            ? dialog.showMessageBox(parent, {
                  type: "info",
                  title: "Доступно обновление Setka",
                  message: `Доступна новая версия Setka v${manifest.version} (текущая v${currentVersion})`,
                  detail,
                  buttons: ["Обновить сейчас", "Позже"],
                  defaultId: 0,
                  cancelId: 1,
              })
            : dialog.showMessageBox({
                  type: "info",
                  title: "Доступно обновление Setka",
                  message: `Доступна новая версия Setka v${manifest.version} (текущая v${currentVersion})`,
                  detail,
                  buttons: ["Обновить сейчас", "Позже"],
                  defaultId: 0,
                  cancelId: 1,
              }));

        if (response === 0) {
            await performInstallFlow(manifest, downloadUrl);
        }
    } catch (err) {
        const message = err instanceof Error ? err.message : String(err);
        console.warn(`[Updater] ${message}`);
        closeSplashWindow();
        ipcChannelSendUpdateStatus(message);
        if (manual && global.mainWindow && !global.mainWindow.isDestroyed()) {
            void dialog.showMessageBox(global.mainWindow, {
                type: "error",
                title: "Проверка обновлений",
                message: "Не удалось проверить обновления.",
                detail: message,
                buttons: ["ОК"],
            });
        }
    } finally {
        isUpdating = false;
    }
}

ipcMain.on("check_updates", () => {
    void checkForUpdatesInBackground(true);
});
ipcMain.on("install_update", () => {
    void checkForUpdatesInBackground(true);
});
