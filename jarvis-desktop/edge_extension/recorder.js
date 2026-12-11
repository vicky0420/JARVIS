(() => {
    if (window.__jarvisTeachRecorderInstalled) return;
    window.__jarvisTeachRecorderInstalled = true;

    let recording = false;
    let lastActionTime = 0;
    const MAX_STEPS = 500;
    const MIN_INTERVAL = 150;

    function isSensitiveField(element) {
        if (!(element instanceof HTMLInputElement ||
              element instanceof HTMLTextAreaElement ||
              element instanceof HTMLSelectElement)) {
            return false;
        }

        const type = (element.type || "").toLowerCase();

        if (["password", "hidden", "file"].includes(type)) return true;

        const metadata = [
            element.name,
            element.id,
            element.getAttribute("placeholder"),
            element.getAttribute("aria-label"),
            element.autocomplete
        ].join(" ").toLowerCase();

        return /password|token|secret|otp|credit.?card|card.?number|cvv|email|phone|address|birth|dob|username|login/.test(metadata);
    }

    function getElementDescription(element) {
        if (!(element instanceof Element)) return {};

        const description = {
            tag: element.tagName.toLowerCase(),
            text: (element.innerText || element.textContent || "").trim().slice(0, 120),
            id: element.id || "",
            name: element.getAttribute("name") || "",
            ariaLabel: element.getAttribute("aria-label") || "",
            role: element.getAttribute("role") || "",
            placeholder: element.getAttribute("placeholder") || "",
            type: element.getAttribute("type") || ""
        };

        if (element.matches("input, textarea, select") &&
            isSensitiveField(element)) {
            description.sensitive = true;
        }

        return description;
    }

    function pushStep(step) {
        if (!recording) return;

        const now = Date.now();
        if (now - lastActionTime < MIN_INTERVAL) return;
        lastActionTime = now;

        chrome.runtime.sendMessage({
            command: "RECORD_STEP",
            step: {
                ...step,
                recordedAt: new Date().toISOString(),
                pageUrl: location.href
            }
        }).catch(() => {});
    }

    // Restore recording state when a new page loads.
    chrome.runtime.sendMessage({
        command: "GET_RECORDING_STATUS"
    }).then(response => {
        recording = Boolean(response && response.ok && response.recording);
    }).catch(() => {
        recording = false;
    });

    document.addEventListener("click", event => {
        if (!recording) return;

        const element = event.target instanceof Element
            ? event.target.closest("a, button, input, select, textarea, [role='button'], [role='link']")
            : null;

        if (!element) return;

        pushStep({
            action: "click",
            element: getElementDescription(element),
            targetUrl: element instanceof HTMLAnchorElement ? element.href : ""
        });
    }, true);

    document.addEventListener("change", event => {
        if (!recording) return;

        const element = event.target;
        if (!(element instanceof HTMLInputElement ||
              element instanceof HTMLTextAreaElement ||
              element instanceof HTMLSelectElement)) return;

        const description = getElementDescription(element);

        if (isSensitiveField(element)) {
            pushStep({
                action: element instanceof HTMLSelectElement ? "select" : "fill",
                element: description,
                valueProtected: true
            });
            return;
        }

        if (element instanceof HTMLSelectElement) {
            pushStep({
                action: "select",
                element: description,
                value: element.value
            });
            return;
        }

        if (element instanceof HTMLInputElement &&
            ["checkbox", "radio"].includes(element.type)) {
            pushStep({
                action: "set_checked",
                element: description,
                checked: element.checked
            });
            return;
        }

        // Never save typed text; only record that a field changed.
        pushStep({
            action: "fill",
            element: description,
            valueProtected: true
        });
    }, true);

    document.addEventListener("submit", event => {
        if (!recording) return;

        pushStep({
            action: "form_submit",
            element: getElementDescription(event.target)
        });
    }, true);

    chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
        if (message.command === "START_RECORDING") {
            recording = true;
            lastActionTime = 0;
            sendResponse({ ok: true, recording: true });
            return;
        }

        if (message.command === "STOP_RECORDING") {
            recording = false;
            sendResponse({ ok: true, recording: false });
            return;
        }

        if (message.command === "GET_RECORDING_STATUS") {
            sendResponse({ ok: true, recording });
        }
    });
})();
