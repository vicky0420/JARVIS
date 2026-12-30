// JARVIS Teach Mode — Background Service Worker
// Maintains recording state across page navigation.

const STORAGE_KEYS = {
    recording: "jarvisRecording",
    steps: "jarvisRecordedSteps",
    skillName: "jarvisSkillName"
};

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
    if (!message || !message.command) {
        return;
    }

    if (message.command === "START_RECORDING") {
        chrome.storage.local.set({
            [STORAGE_KEYS.recording]: true,
            [STORAGE_KEYS.steps]: [],
            [STORAGE_KEYS.skillName]: message.skillName || "Untitled Skill"
        }).then(() => {
            sendResponse({ ok: true, recording: true });
        }).catch(error => {
            sendResponse({ ok: false, error: error.message });
        });

        return true;
    }

    if (message.command === "STOP_RECORDING") {
        chrome.storage.local.set({
            [STORAGE_KEYS.recording]: false
        }).then(() => chrome.storage.local.get(STORAGE_KEYS.steps))
          .then(data => {
              sendResponse({
                  ok: true,
                  recording: false,
                  steps: data[STORAGE_KEYS.steps] || []
              });
          }).catch(error => {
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
        chrome.storage.local.get([
            STORAGE_KEYS.recording,
            STORAGE_KEYS.steps
        ]).then(data => {
            if (!data[STORAGE_KEYS.recording]) {
                sendResponse({ ok: true, recorded: false });
                return;
            }

            const steps = data[STORAGE_KEYS.steps] || [];
            steps.push(message.step);

            return chrome.storage.local.set({
                [STORAGE_KEYS.steps]: steps
            }).then(() => {
                sendResponse({ ok: true, recorded: true });
            });
        }).catch(error => {
            sendResponse({ ok: false, error: error.message });
        });

        return true;
    }
});