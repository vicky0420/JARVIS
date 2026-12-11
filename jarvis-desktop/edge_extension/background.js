const STORAGE_KEYS = {
    recording: "jarvisRecording",
    steps: "jarvisRecordedSteps",
    skillName: "jarvisSkillName"
};

let operationQueue = Promise.resolve();

function serialize(operation) {
    const result = operationQueue.then(operation, operation);
    operationQueue = result.catch(() => {});
    return result;
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
    if (!message || !message.command) return;

    if (message.command === "START_RECORDING") {
        serialize(async () => {
            await chrome.storage.local.set({
                [STORAGE_KEYS.recording]: true,
                [STORAGE_KEYS.steps]: [],
                [STORAGE_KEYS.skillName]: message.skillName || "Untitled Skill"
            });

            return { ok: true, recording: true };
        }).then(sendResponse).catch(error => {
            sendResponse({ ok: false, error: error.message });
        });

        return true;
    }

    if (message.command === "STOP_RECORDING") {
        serialize(async () => {
            await chrome.storage.local.set({
                [STORAGE_KEYS.recording]: false
            });

            const data = await chrome.storage.local.get(STORAGE_KEYS.steps);

            return {
                ok: true,
                recording: false,
                steps: data[STORAGE_KEYS.steps] || []
            };
        }).then(sendResponse).catch(error => {
            sendResponse({ ok: false, error: error.message });
        });

        return true;
    }

    if (message.command === "GET_RECORDING_STATUS") {
        chrome.storage.local.get([
            STORAGE_KEYS.recording,
            STORAGE_KEYS.steps,
            STORAGE_KEYS.skillName
        ]).then(data => {
            sendResponse({
                ok: true,
                recording: Boolean(data[STORAGE_KEYS.recording]),
                steps: data[STORAGE_KEYS.steps] || [],
                skillName: data[STORAGE_KEYS.skillName] || ""
            });
        }).catch(error => {
            sendResponse({ ok: false, error: error.message });
        });

        return true;
    }

    if (message.command === "RECORD_STEP") {
        serialize(async () => {
            const data = await chrome.storage.local.get([
                STORAGE_KEYS.recording,
                STORAGE_KEYS.steps
            ]);

            if (!data[STORAGE_KEYS.recording]) {
                return { ok: true, recorded: false };
            }

            const steps = data[STORAGE_KEYS.steps] || [];

            if (steps.length >= 500) {
                return { ok: false, error: "Maximum of 500 actions reached." };
            }

            steps.push(message.step);

            await chrome.storage.local.set({
                [STORAGE_KEYS.steps]: steps
            });

            return { ok: true, recorded: true };
        }).then(sendResponse).catch(error => {
            sendResponse({ ok: false, error: error.message });
        });

        return true;
    }
});
