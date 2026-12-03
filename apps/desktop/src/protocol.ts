/*
Copyright 2024 New Vector Ltd.
Copyright 2020 The Matrix.org Foundation C.I.C.

SPDX-License-Identifier: AGPL-3.0-only OR GPL-3.0-only OR LicenseRef-Element-Commercial
Please see LICENSE files in the repository root for full details.
*/

import { app, ipcMain } from "electron";
import { URL } from "node:url";
import path from "node:path";
import fs from "node:fs";
import { randomUUID } from "node:crypto";

const LEGACY_PROTOCOL = "setka";
const SEARCH_PARAM = "element-desktop-ssoid";
const STORE_FILE_NAME = "sso-sessions.json";

// we getPath userData before electron-main changes it, so this is the default value
const storePath = path.join(app.getPath("userData"), STORE_FILE_NAME);

export default class ProtocolHandler {
    private readonly store: Record<string, string> = {};
    private readonly sessionId: string;

    public constructor(private readonly protocol: string) {
        // get all args except `hidden` as it'd mean the app would not get focused
        // XXX: passing args to protocol handlers only works on Windows, so unpackaged deep-linking
        // --profile/--profile-dir are passed via the SEARCH_PARAM var in the callback url
        const args = process.argv.slice(1).filter((arg) => arg !== "--hidden" && arg !== "-hidden");
        if (app.isPackaged) {
            app.setAsDefaultProtocolClient(this.protocol, process.execPath, args);
            app.setAsDefaultProtocolClient(LEGACY_PROTOCOL, process.execPath, args);
        } else if (process.platform === "win32") {
            // on Mac/Linux this would just cause the electron binary to open
            // special handler for running without being packaged, e.g `electron .` by passing our app path to electron
            app.setAsDefaultProtocolClient(this.protocol, process.execPath, [app.getAppPath(), ...args]);
            app.setAsDefaultProtocolClient(LEGACY_PROTOCOL, process.execPath, [app.getAppPath(), ...args]);
        }

        if (process.platform === "darwin") {
            // Protocol handler for macos
            app.on("open-url", (ev, url) => {
                ev.preventDefault();
                this.processUrl(url);
            });
        } else {
            // Protocol handler for win32/Linux
            app.on("second-instance", (ev, commandLine) => {
                const url = commandLine[commandLine.length - 1];
                if (!url.includes("setka")) return;
                this.processUrl(url);
            });
        }

        this.store = this.readStore();
        this.sessionId = randomUUID();

        ipcMain.handle("getProtocol", this.onGetProtocol);
    }

    private readonly onGetProtocol = (): { protocol: string; sessionId: string } => {
        return {
            protocol: this.protocol,
            sessionId: this.sessionId,
        };
    };

    private processUrl(url: string): void {
        if (!global.mainWindow) return;

        const parsed = new URL(url);
        // sanity check: we only register for the one protocol, so we shouldn't
        // be getting anything else unless the user is forcing a URL to open
        // with the Element app.
        if (!parsed.protocol.includes("setka")) {
            console.log("Ignoring unexpected protocol: ", parsed.protocol);
            return;
        }

        const urlToLoad = new URL("vector://vector/webapp/");
        // ignore anything other than the search (used for SSO login redirect)
        // and the hash (for general element deep links)
        // There's no reason to allow anything else, particularly other paths,
        // since this would allow things like the internal jitsi wrapper to
        // be loaded, which would get the app stuck on that page and generally
        // be a bit strange and confusing.
        urlToLoad.search = parsed.search;
        urlToLoad.hash = parsed.hash;

        console.log("Opening URL: ", urlToLoad.href);
        void global.mainWindow.loadURL(urlToLoad.href);
    }

    private readStore(): Record<string, string> {
        try {
            const s = fs.readFileSync(storePath, { encoding: "utf8" });
            const o = JSON.parse(s);
            return typeof o === "object" ? o : {};
        } catch {
            return {};
        }
    }

    private writeStore(): void {
        fs.writeFileSync(storePath, JSON.stringify(this.store));
    }

    public initialise(userDataPath: string): void {
        for (const key in this.store) {
            // ensure each instance only has one (the latest) session ID to prevent the file growing unbounded
            if (this.store[key] === userDataPath) {
                delete this.store[key];
                break;
            }
        }
        this.store[this.sessionId] = userDataPath;
        this.writeStore();
    }

    public getProfileFromDeeplink(args: string[]): string | undefined {
        // check if we are passed a profile in the SSO callback url
         const deeplinkUrl = args.find(
            (arg) => arg.includes("setka") || arg.includes(SEARCH_PARAM),
        );
        
        if (deeplinkUrl) {
            // Создаем объект URL. Если ссылка пришла в кривом формате (без http/setka), оборачиваем её безопасным парсером
            let parsedUrl: URL;
            try {
                // Если ссылка начинается с url:setka или setka://, временно приводим к http для корректного разбора класса URL
                const cleanUrl = deeplinkUrl.replace(/^(url:setka|setka):\/\/?/, "http://localhost/");
                parsedUrl = new URL(cleanUrl);
            } catch (e) {
                console.error("Failed to parse deeplink URL", e);
                return;
            }

            const store = this.readStore();
            let sessionId: string | null = null;

            // 1. Сначала пробуем найти ssoid в обычных query-параметрах (?param=value)
            sessionId = parsedUrl.searchParams.get(SEARCH_PARAM);

            // 2. Если там пусто, ищем в хэш-фрагменте (#state=...)
            if (!sessionId && parsedUrl.hash) {
                // Превращаем хэш-строку "#state=XYZ&code=ABC" в стандартные параметры
                const hashParams = new URLSearchParams(parsedUrl.hash.substring(1));
                
                // Проверяем параметр element-desktop-ssoid в хэше
                sessionId = hashParams.get(SEARCH_PARAM);

                // Если его там нет в чистом виде, вытаскиваем из параметра state (как в OIDC flow у Element)
                if (!sessionId && hashParams.has("state")) {
                    const stateStr = hashParams.get("state")!;
                    if (stateStr.includes(`:${SEARCH_PARAM}:`)) {
                        sessionId = stateStr.split(`:${SEARCH_PARAM}:`)[1];
                    } else if (stateStr.includes(`${SEARCH_PARAM}:`)) {
                        sessionId = stateStr.split(`${SEARCH_PARAM}:`)[1];
                    }
                }
            }

            // 3. Если sessionId успешно найден, передаем его приложению
            if (sessionId && store[sessionId]) {
                console.log("Forwarding to profile: ", store[sessionId]);
                return store[sessionId];
            } else {
                console.warn("Session ID not found in store or URL. ID:", sessionId);
            }
        }
    }
}
