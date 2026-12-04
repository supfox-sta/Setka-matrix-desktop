/*
Copyright 2023, 2024 New Vector Ltd.

SPDX-License-Identifier: AGPL-3.0-only OR GPL-3.0-only OR LicenseRef-Element-Commercial
Please see LICENSE files in the repository root for full details.
*/

import type { Streams } from "electron";

type DisplayMediaCallback = (streams: Streams) => void;

export interface PendingDisplayMediaRequest {
    callback: DisplayMediaCallback;
    audioRequested: boolean;
}

let pendingDisplayMediaRequest: PendingDisplayMediaRequest | null = null;

export const getDisplayMediaCallback = (): DisplayMediaCallback | null => {
    return pendingDisplayMediaRequest?.callback ?? null;
};

export const getPendingDisplayMediaRequest = (): PendingDisplayMediaRequest | null => {
    return pendingDisplayMediaRequest;
};

export const setDisplayMediaCallback = (
    callback: DisplayMediaCallback | null,
    audioRequested = true,
): void => {
    pendingDisplayMediaRequest = callback ? { callback, audioRequested } : null;
};
