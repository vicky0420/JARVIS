(() => {
    if (window.__jarvisTeachRecorderInstalled) {
        return;
    }

    window.__jarvisTeachRecorderInstalled = true;

    let recording = false;
    let steps = [];
    let lastActionTime = 0;

    const MAX_STEPS = 500;
    const MIN_ACTION_INTERVAL_MS = 150;

    function getElementDescription(element) {
        if (!(element instanceof Element)) {
            return null;
        }

        const tag = element.tagName.toLowerCase();

        // Avoid recording password fields or their values.
        if (
            element instanceof HTMLInputElement &&
            element.type.toLowerCase() === "password"
        ) {
            return {
                tag,
                type: "password",
                protected: true
            };
        }

        const description = {
            tag,
            text: (element.innerText || element.textContent || "")
                .trim()
                .slice(0, 100)
        };

        if (element.id) {
            description.id = element.id;
        }

        const name = element.getAttribute("name");
        if (name) {
            description.name = name;
        }

        const ariaLabel = element.getAttribute("aria-label");
        if (ariaLabel) {
            description.ariaLabel = ariaLabel;
        }

        const role = element.getAttribute("role");
        if (role) {
            description.role = role;
        }

        const placeholder = element.getAttribute("placeholder");
        if (placeholder) {
            description.placeholder = placeholder;
        }

        const type = element.getAttribute("type");
        if (type) {
            description.type = type;
        }

        return description;
    }

    function isSensitiveField(element) {
        if (!(element instanceof HTMLInputElement ||
              element instanceof HTMLTextAreaElement ||
              element instanceof HTMLSelectElement)) {
            return true;
        }

        if (
            element instanceof HTMLInputElement &&
            ["password", "hidden", "file"].includes(
                element.type.toLowerCase()
            )
        ) {
            return true;
        }

        const metadata = [
            element.name,
            element.id,
            element.autocomplete,
            element.getAttribute("placeholder"),
            element.getAttribute("aria-label")
        ].join(" ").toLowerCase();

        const sensitiveTerms =
            /password|passwd|secret|token|otp|one.?time.?code|credit.?card|card.?number|cvv|cvc|security.?code|bank.?account|email|e-mail|phone|mobile|address|date.?of.?birth|dob|username|user.?name|login/i;

        return sensitiveTerms.test(metadata);
    }

    function pushStep(step) {
        if (!recording || steps.length >= MAX_STEPS) {
            return;
        }

        const now = Date.now();

        if (now - lastActionTime < MIN_ACTION_INTERVAL_MS) {
            return;
        }

        lastActionTime = now;

        steps.push({
            ...step,
            recordedAt: new Date().toISOString(),
            pageUrl: location.href
        });
    }

    function findInteractiveElement(target) {
        if (!(target instanceof Element)) {
            return null;
        }

        return target.closest(
            "a, button, input, textarea, select, " +
            "[role='button'], [role='link'], [role='checkbox'], " +
            "[role='radio'], [role='option'], [contenteditable='true']"
        );
    }

    document.addEventListener("click", event => {
        if (!recording) {
            return;
        }

        const element = findInteractiveElement(event.target);

        if (!element) {
            return;
        }

        const description = getElementDescription(element);

        if (!description) {
            return;
        }

        pushStep({
            action: "click",
            element: description
        });
    }, true);

    document.addEventListener("change", event => {
        if (!recording) {
            return;
        }

        const element = event.target;

        if (!(element instanceof Element)) {
            return;
        }

        const description = getElementDescription(element);

        if (!description) {
            return;
        }

        if (element instanceof HTMLSelectElement) {
            if (isSensitiveField(element)) {
                pushStep({
                    action: "select",
                    element: description,
                    valueProtected: true
                });
                return;
            }

            pushStep({
                action: "select",
                element: description,
                value: element.value
            });

            return;
        }

        if (element instanceof HTMLInputElement) {
            const type = element.type.toLowerCase();

            if (type === "checkbox" || type === "radio") {
                pushStep({
                    action: "set_checked",
                    element: description,
                    checked: element.checked
                });
                return;
            }
        }

        if (
            element instanceof HTMLInputElement ||
            element instanceof HTMLTextAreaElement
        ) {
            if (isSensitiveField(element)) {
                pushStep({
                    action: "fill",
                    element: description,
                    valueProtected: true
                });
                return;
            }

            // Record only that this field changed, not what was entered.
            pushStep({
                action: "fill",
                element: description,
                valueProtected: true
            });
        }
    }, true);

    document.addEventListener("submit", event => {
        if (!recording) {
            return;
        }

        const form = event.target;

        if (!(form instanceof HTMLFormElement)) {
            return;
        }

        pushStep({
            action: "form_submit",
            element: getElementDescription(form),
            pageUrl: location.href
        });
    }, true);

    chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
        if (!message || typeof message.command !== "string") {
            return;
        }

        if (message.command === "START_RECORDING") {
            steps = [];
            recording = true;
            lastActionTime = 0;

            sendResponse({
                ok: true,
                message: "Recording started."
            });

            return;
        }

        if (message.command === "STOP_RECORDING") {
            recording = false;

            sendResponse({
                ok: true,
                steps: steps.slice(),
                message: "Recording stopped."
            });

            return;
        }

        if (message.command === "GET_RECORDING_STATUS") {
            sendResponse({
                ok: true,
                recording,
                count: steps.length
            });

            return;
        }
    });
})();