# WorkflowCapture Browser Extension (MV3)

The Manifest V3 browser extension in `apps/browser-extension/` records browser actions on a single user-approved origin and exports a `WorkflowCapture` v1 JSON recording compatible with `workflowcapture.compiler`.

## Permissions and Popup Gesture Model

- Static `permissions`: `["storage", "tabs", "downloads", "scripting"]`. No host permissions, `<all_urls>` grants, or static `content_scripts` are declared at install time.
- `optional_host_permissions`: `["http://*/*", "https://*/*"]`.
- Clicking **Start recording** in the action popup (`popup.ts`) invokes `chrome.permissions.request({ origins: ["<origin>/*"] })` directly from the popup's user-gesture handler while sending an `arm` message to the service worker (`background.ts`).
- Because Chrome closes the extension action popup as soon as the native host-permission dialog takes focus, `background.ts` listens for `chrome.permissions.onAdded` to activate recording on the armed `(tabId, origin)` once the user clicks **Allow**, verifies `chrome.permissions.contains`, registers a dynamic content script scoped only to the granted origin via `chrome.scripting.registerContentScripts`, and injects `content.js` into the already-open tab via `chrome.scripting.executeScript`.
- Control messages (`state`, `arm`, `disarm`, `start`, `stop`, `export`) are restricted to extension pages (`!sender.tab && sender.id === chrome.runtime.id`), and `event` messages are restricted to the active tab and granted origin (`sender.id === chrome.runtime.id`, `sender.origin` in `allowed`).
- Starting a new session resets `allowed_origins` and recording state to the newly granted origin; stopping clears `allowed_origins` and unregisters the dynamic content script.
- If the user clicks **Deny**, `chrome.permissions.onAdded` does not fire, host permission remains `false`, and no events are recorded.

## Content Script Packaging and Redaction

- `scripts/package.mjs` packages `dist/` for unpacked MV3 loading and bundles `dist/urls.js`, `dist/selectors.js`, `dist/observe.js`, and `dist/content.js` into `dist/content.js` as a self-contained classic-script IIFE (MV3 `chrome.scripting.executeScript` and `registerContentScripts` do not support static ES module `import` statements).
- `urls.ts` aligns sensitive-key, sensitive-query-key (including bare `code=`), and sensitive-value patterns with `workflowcapture.schema`, drops URLs containing embedded credentials, drops query parameters whose key or value matches sensitive patterns, and preserves sanitized hash-routed SPA fragments (`#Account/view/123`) while stripping sensitive segments, query keys, or tokens.
- `selectors.ts` matches the Playwright recorder's selector strategy:
  - Ignores untrusted events, password/hidden/file/checkbox/radio input types, hidden subtrees, and fields whose descriptors (`name`, `id`, `autocomplete`, `placeholder`, `aria-label`, `aria-labelledby`, and `<label>` text) match sensitive patterns (plus `cc-type` and `cc-name` autocomplete tokens).
  - Computes accessible names (`aria-labelledby`, `aria-label`, `alt`, button input `value`/`Submit`/`Reset`, `<svg><title>`, `::before`/`::after`, descendant content, and `title` fallback) for `role` selectors, omitting the `role` selector when the name cannot be computed or contains private-use glyphs.
  - Builds unique CSS selectors using `id`, `name`, and non-sensitive `data-*` attributes and up to 20 ancestor levels, emitting no `css` selector when none is unique.
- `observe.ts` emits non-action `observe` events (`{"kind":"observe","url":...,"timestamp":...,"selectors":[{"kind":"css","value":...}],"value":...}`) when a non-sensitive value entered via a recorded `fill` on the current page (length 3–500) becomes newly visible inside a non-form-control element (skipping `script`/`style`/`template`/`option`, `input`/`textarea`/`select`, `contenteditable`, and their descendants) with a unique CSS selector within 5 seconds of a trusted recorded click. At most one `observe` event is emitted per value and at most 5 per click, in field-fill order. Observation stops on the next recorded interaction, navigation, or the 5-second deadline.
- `core.ts` accepts `navigate`, `click`, `fill`, `select`, and `observe` events, filters non-approved origins, coalesces consecutive `fill` events across trailing `observe` events without letting `observe` break coalescing, and validates `observe` events to require `css` selectors and non-sensitive values.
- `background.ts` serializes all state updates through an async queue backed by `chrome.storage.local` so service-worker restarts do not lose session state or race with `chrome.tabs.onUpdated`. Same-document (hash and history) navigations reported via `chrome.tabs.onUpdated` retain sanitized fragments and are attributed `context.navigation_source: "ui"` when they follow a recorded click (unaffected by intermediate `observe` events).

## Build and Test

```bash
cd apps/browser-extension
npm install
npm test
```

Load `apps/browser-extension/dist` as an unpacked extension in Chromium.

## Live Verification Summary

Verified against live Dolibarr (`http://127.0.0.1:18681`) using Playwright's bundled Chromium in headed mode inside a Docker container with `Xvfb`, `openbox`, and `xdotool`:

- Opened the real action popup over the Dolibarr tab (`chrome.action.openPopup()`).
- Answered the native Chrome host-permission dialog using synthetic OS-level input (`xdotool`) to **Deny** (confirming `permissions.contains` stayed `false` and nothing was recorded) and to **Allow** (confirming only the approved origin was recorded).
- Recorded a multi-step Dolibarr login and customer-creation flow, stopped recording, and exported JSON via the popup UI; verified password and sensitive fields never appeared in `chrome.storage.local` or the exported JSON and confirmed `workflowcapture.compiler.compile_recording` and `workflowcapture.executor._resolve_selector` resolved every exported selector uniquely.
