/*
Copyright 2026 Setka Matrix

SPDX-License-Identifier: AGPL-3.0-only OR GPL-3.0-only OR LicenseRef-Element-Commercial
Please see LICENSE files in the repository root for full details.
*/

import { app, BrowserWindow, ipcMain } from "electron";
import path, { dirname } from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = dirname(fileURLToPath(import.meta.url));

let settingsWindow: BrowserWindow | null = null;

function buildSettingsHtml(version: string, isWin: boolean): string {
    const safeVersion = version.replace(/[<>&"]/g, "");
    return `<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8" />
<title>Настройки Setka Desktop</title>
<style>
  * { box-sizing: border-box; }
  html, body {
    margin: 0;
    padding: 0;
    background: #0b0d12;
    color: #eef1f7;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    user-select: none;
  }
  .wrap { padding: 20px 22px 24px; display: flex; flex-direction: column; gap: 14px; }
  h1 { margin: 0 0 4px; font-size: 18px; font-weight: 600; }
  .sub { font-size: 12px; color: #8c96a8; margin-bottom: 4px; }
  .card {
    background: #141821;
    border: 1px solid rgba(255,255,255,0.08);
    border-radius: 12px;
    padding: 14px 16px;
    display: flex;
    flex-direction: column;
    gap: 14px;
  }
  .row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 14px;
  }
  .row-info { display: flex; flex-direction: column; gap: 2px; }
  .row-title { font-size: 14px; font-weight: 500; }
  .row-desc { font-size: 12px; color: #8c96a8; }
  select {
    background: #0b0d12;
    color: #eef1f7;
    border: 1px solid rgba(255,255,255,0.16);
    border-radius: 8px;
    padding: 6px 10px;
    font-size: 13px;
    outline: none;
  }
  .switch { position: relative; width: 40px; height: 22px; flex-shrink: 0; cursor: pointer; }
  .switch input { opacity: 0; width: 0; height: 0; position: absolute; }
  .track {
    position: absolute; inset: 0;
    background: rgba(255,255,255,0.18);
    border-radius: 999px;
    transition: background 150ms ease;
  }
  .switch input:checked + .track { background: #0dbd8b; }
  .thumb {
    position: absolute; top: 3px; left: 3px;
    width: 16px; height: 16px; border-radius: 50%;
    background: #fff;
    transition: transform 150ms ease;
  }
  .switch input:checked + .track .thumb { transform: translateX(18px); }
  .footer {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding-top: 4px;
  }
  .ver { font-size: 12px; color: #8c96a8; }
  button {
    background: #4f7cff;
    color: #fff;
    border: none;
    border-radius: 8px;
    padding: 8px 14px;
    font-size: 13px;
    font-weight: 500;
    cursor: pointer;
  }
  button:hover { background: #3e6cf0; }
</style>
</head>
<body>
  <div class="wrap">
    <div>
      <h1>Настройки Setka Desktop</h1>
      <div class="sub">Параметры приложения Windows</div>
    </div>

    <div class="card">
      <div class="row">
        <div class="row-info">
          <div class="row-title">Автозапуск при старте системы</div>
          <div class="row-desc">Запускать Setka автоматически при входе в Windows</div>
        </div>
        <select id="autoLaunch">
          <option value="disabled">Выключен</option>
          <option value="enabled">Обычный запуск</option>
          <option value="minimised">Свёрнутым в трей</option>
        </select>
      </div>

      <div class="row">
        <div class="row-info">
          <div class="row-title">Сворачивать в трей</div>
          <div class="row-desc">При закрытии окна оставлять приложение в трее</div>
        </div>
        <label class="switch">
          <input type="checkbox" id="showTrayIcon" />
          <span class="track"><span class="thumb"></span></span>
        </label>
      </div>

      <div class="row">
        <div class="row-info">
          <div class="row-title">Предупреждать при выходе</div>
          <div class="row-desc">Спрашивать подтверждение перед закрытием клиента</div>
        </div>
        <label class="switch">
          <input type="checkbox" id="warnBeforeExit" />
          <span class="track"><span class="thumb"></span></span>
        </label>
      </div>

      <div class="row">
        <div class="row-info">
          <div class="row-title">Аппаратное ускорение (GPU)</div>
          <div class="row-desc">Применится после перезапуска приложения</div>
        </div>
        <label class="switch">
          <input type="checkbox" id="enableHardwareAcceleration" />
          <span class="track"><span class="thumb"></span></span>
        </label>
      </div>

      ${
          isWin
              ? `<div class="row">
        <div class="row-info">
          <div class="row-title">Защита от захвата экрана</div>
          <div class="row-desc">Скрывать окно Setka при записи экрана</div>
        </div>
        <label class="switch">
          <input type="checkbox" id="enableContentProtection" />
          <span class="track"><span class="thumb"></span></span>
        </label>
      </div>`
              : ""
      }
    </div>

    <div class="footer">
      <div class="ver">Версия: v${safeVersion}</div>
      <button id="checkUpdates" type="button">Проверить обновления</button>
    </div>
  </div>

  <script>
    (async function () {
      const api = window.electron;
      if (!api) return;

      const autoLaunchEl = document.getElementById("autoLaunch");
      const trayEl = document.getElementById("showTrayIcon");
      const warnEl = document.getElementById("warnBeforeExit");
      const hwEl = document.getElementById("enableHardwareAcceleration");
      const protectEl = document.getElementById("enableContentProtection");

      try {
        const [autoLaunch, showTrayIcon, warnBeforeExit, hwAccel, contentProtection] = await Promise.all([
          api.getSettingValue("Electron.autoLaunch"),
          api.getSettingValue("Electron.showTrayIcon"),
          api.getSettingValue("Electron.warnBeforeExit"),
          api.getSettingValue("Electron.enableHardwareAcceleration"),
          protectEl ? api.getSettingValue("Electron.enableContentProtection") : Promise.resolve(false),
        ]);
        autoLaunchEl.value = autoLaunch || "disabled";
        trayEl.checked = Boolean(showTrayIcon);
        warnEl.checked = warnBeforeExit !== false;
        hwEl.checked = hwAccel !== false;
        if (protectEl) protectEl.checked = Boolean(contentProtection);
      } catch (e) {
        console.error(e);
      }

      autoLaunchEl.addEventListener("change", () => api.setSettingValue("Electron.autoLaunch", autoLaunchEl.value));
      trayEl.addEventListener("change", () => api.setSettingValue("Electron.showTrayIcon", trayEl.checked));
      warnEl.addEventListener("change", () => api.setSettingValue("Electron.warnBeforeExit", warnEl.checked));
      hwEl.addEventListener("change", () => api.setSettingValue("Electron.enableHardwareAcceleration", hwEl.checked));
      if (protectEl) {
        protectEl.addEventListener("change", () =>
          api.setSettingValue("Electron.enableContentProtection", protectEl.checked),
        );
      }

      document.getElementById("checkUpdates").addEventListener("click", () => {
        api.send("check_updates");
      });
    })();
  </script>
</body>
</html>`;
}

export function openDesktopSettingsWindow(): void {
    if (settingsWindow && !settingsWindow.isDestroyed()) {
        settingsWindow.show();
        settingsWindow.focus();
        return;
    }

    const preloadScript = path.normalize(`${__dirname}/preload.cjs`);
    settingsWindow = new BrowserWindow({
        width: 480,
        height: 440,
        resizable: false,
        maximizable: false,
        minimizable: false,
        autoHideMenuBar: true,
        backgroundColor: "#0b0d12",
        title: "Настройки Setka Desktop",
        icon: global.trayConfig?.icon_path,
        parent: global.mainWindow && !global.mainWindow.isDestroyed() ? global.mainWindow : undefined,
        webPreferences: {
            preload: preloadScript,
            nodeIntegration: false,
            contextIsolation: true,
        },
    });

    if (process.platform !== "darwin") {
        settingsWindow.setMenuBarVisibility(false);
        settingsWindow.removeMenu();
    }

    settingsWindow.on("closed", () => {
        settingsWindow = null;
    });

    const html = buildSettingsHtml(app.getVersion(), process.platform === "win32");
    void settingsWindow.loadURL(`data:text/html;charset=utf-8,${encodeURIComponent(html)}`);
}

ipcMain.on("open_desktop_settings", () => {
    openDesktopSettingsWindow();
});
