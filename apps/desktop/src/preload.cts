/*
Copyright 2024 New Vector Ltd.
Copyright 2018, 2019 , 2021 New Vector Ltd

SPDX-License-Identifier: AGPL-3.0-only OR GPL-3.0-only OR LicenseRef-Element-Commercial
Please see LICENSE files in the repository root for full details.
*/

// This file is compiled to CommonJS rather than ESM otherwise the browser chokes on the import statement.

import { ipcRenderer, contextBridge, IpcRendererEvent } from "electron";

// Expose only expected IPC wrapper APIs to the renderer process to avoid
// handing out generalised messaging access.

const CHANNELS = [
    "app_onAction",
    "before-quit",
    "check_updates",
    "install_update",
    "ipcCall",
    "ipcReply",
    "loudNotification",
    "preferences",
    "seshat",
    "seshatReply",
    "setBadgeCount",
    "update-downloaded",
    "userDownloadCompleted",
    "userDownloadAction",
    "openDesktopCapturerSourcePicker",
    "open_desktop_settings",
    "updater_retry",
    "updater_continue",
    "userAccessToken",
    "homeserverUrl",
    "serverSupportedVersions",
    "showToast",
];

interface MinimalStorage {
    getItem(key: string): string | null;
    setItem(key: string, value: string): void;
}
interface MinimalElement {
    id: string;
    className: string;
    textContent: string | null;
    type?: string;
    checked?: boolean;
    style: Record<string, string>;
    firstChild: MinimalElement | null;
    appendChild(child: MinimalElement): void;
    insertBefore(child: MinimalElement, ref: MinimalElement | null): void;
    addEventListener(event: string, listener: () => void): void;
}
interface MinimalDocument {
    head: MinimalElement | null;
    body: MinimalElement | null;
    getElementById(id: string): MinimalElement | null;
    querySelector(selector: string): MinimalElement | null;
    createElement(tag: string): MinimalElement;
}

const win = globalThis as unknown as {
    localStorage?: MinimalStorage;
    document?: MinimalDocument;
    MutationObserver?: new (cb: () => void) => {
        observe(target: MinimalElement, options: { childList: boolean; subtree: boolean }): void;
        disconnect(): void;
    };
};

// Setka: always enforce dark theme in renderer settings before web app boots.
function enforceDarkTheme(): void {
    try {
        const storage = win.localStorage;
        if (!storage) return;
        const raw = storage.getItem("mx_local_settings");
        const parsed = raw ? (JSON.parse(raw) as Record<string, unknown>) : {};
        if (parsed["theme"] !== "dark" || parsed["use_system_theme"] !== false) {
            parsed["theme"] = "dark";
            parsed["use_system_theme"] = false;
            storage.setItem("mx_local_settings", JSON.stringify(parsed));
        }
    } catch {
        // ignore storage errors
    }
}

enforceDarkTheme();

// Setka: share system audio state for the screen-share picker toggle.
let shareScreenAudio = true;

function ensureShareAudioStyles(doc: MinimalDocument): void {
    if (doc.getElementById("setka-share-audio-style")) return;
    const style = doc.createElement("style");
    style.id = "setka-share-audio-style";
    style.textContent = `
        #setka-share-audio-toggle {
            margin-right: auto;
            display: inline-flex;
            align-items: center;
            gap: 10px;
            cursor: pointer;
            user-select: none;
            font-size: 13px;
            font-weight: 500;
            color: var(--cpd-color-text-primary, #e6eaf2);
        }
        #setka-share-audio-toggle input {
            position: absolute;
            opacity: 0;
            width: 0;
            height: 0;
        }
        .setka-switch-track {
            position: relative;
            width: 38px;
            height: 22px;
            border-radius: 999px;
            background: rgba(255, 255, 255, 0.2);
            transition: background 150ms ease;
            flex-shrink: 0;
        }
        #setka-share-audio-toggle input:checked + .setka-switch-track {
            background: #0dbd8b;
        }
        .setka-switch-thumb {
            position: absolute;
            top: 3px;
            left: 3px;
            width: 16px;
            height: 16px;
            border-radius: 50%;
            background: #ffffff;
            transition: transform 150ms ease;
        }
        #setka-share-audio-toggle input:checked + .setka-switch-track .setka-switch-thumb {
            transform: translateX(16px);
        }
    `;
    doc.head?.appendChild(style);
}

function injectShareAudioToggle(): boolean {
    const doc = win.document;
    if (!doc) return false;
    const buttonsRow = doc.querySelector(".mx_desktopCapturerSourcePicker .mx_Dialog_buttons");
    if (!buttonsRow) return false;
    if (doc.getElementById("setka-share-audio-toggle")) return true;

    ensureShareAudioStyles(doc);
    buttonsRow.style["display"] = "flex";
    buttonsRow.style["alignItems"] = "center";

    const label = doc.createElement("label");
    label.id = "setka-share-audio-toggle";

    const checkbox = doc.createElement("input");
    checkbox.type = "checkbox";
    checkbox.checked = shareScreenAudio;
    checkbox.addEventListener("change", () => {
        shareScreenAudio = Boolean(checkbox.checked);
    });

    const track = doc.createElement("span");
    track.className = "setka-switch-track";
    const thumb = doc.createElement("span");
    thumb.className = "setka-switch-thumb";
    track.appendChild(thumb);

    const text = doc.createElement("span");
    text.textContent = "Поделиться со звуком";

    label.appendChild(checkbox);
    label.appendChild(track);
    label.appendChild(text);

    buttonsRow.insertBefore(label, buttonsRow.firstChild);
    return true;
}

ipcRenderer.on("openDesktopCapturerSourcePicker", () => {
    if (injectShareAudioToggle()) return;
    const doc = win.document;
    const Observer = win.MutationObserver;
    if (!doc?.body || !Observer) return;
    const observer = new Observer(() => {
        if (injectShareAudioToggle()) {
            observer.disconnect();
        }
    });
    observer.observe(doc.body, { childList: true, subtree: true });
    setTimeout(() => observer.disconnect(), 5000);
});

contextBridge.exposeInMainWorld("electron", {
    on(channel: string, listener: (event: IpcRendererEvent, ...args: any[]) => void): void {
        if (!CHANNELS.includes(channel)) {
            console.error(`Unknown IPC channel ${channel} ignored`);
            return;
        }
        ipcRenderer.on(channel, listener);
    },
    send(channel: string, ...args: any[]): void {
        if (!CHANNELS.includes(channel)) {
            console.error(`Unknown IPC channel ${channel} ignored`);
            return;
        }
        if (channel === "ipcCall" && args[0]?.name === "callDisplayMediaCallback") {
            const payload = args[0] as { args?: unknown[] };
            const callArgs = Array.isArray(payload.args) ? [...payload.args] : [];
            callArgs[1] = shareScreenAudio;
            ipcRenderer.send(channel, { ...payload, args: callArgs });
            return;
        }
        ipcRenderer.send(channel, ...args);
    },

    async initialise(): Promise<{
        protocol: string;
        sessionId: string;
        config: IConfigOptions;
        supportedSettings: Record<string, boolean>;
        /**
         * Do we need to render badge overlays for new notifications?
         */
        supportsBadgeOverlay: boolean;
    }> {
        enforceDarkTheme();
        ipcRenderer.emit("initialise");
        const [{ protocol, sessionId }, config, supportedSettings] = await Promise.all([
            ipcRenderer.invoke("getProtocol"),
            ipcRenderer.invoke("getConfig"),
            ipcRenderer.invoke("getSupportedSettings"),
        ]);
        return { protocol, sessionId, config, supportedSettings, supportsBadgeOverlay: process.platform === "win32" };
    },

    async setSettingValue(settingName: string, value: any): Promise<void> {
        return ipcRenderer.invoke("setSettingValue", settingName, value);
    },
    async getSettingValue(settingName: string): Promise<any> {
        return ipcRenderer.invoke("getSettingValue", settingName);
    },
});
