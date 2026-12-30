const statusElement = document.getElementById("status");
const messageElement = document.getElementById("message");
const skillNameInput = document.getElementById("skillName");

const startBtn = document.getElementById("startBtn");
const stopBtn = document.getElementById("stopBtn");
const saveBtn = document.getElementById("saveBtn");

let recordedSteps = [];
let recording = false;

function showMessage(message) {
    messageElement.textContent = message;
}

function updateStatus(isRecording) {
    recording = isRecording;

    statusElement.replaceChildren();

    const dot = document.createElement("span");
    dot.className = isRecording ? "dot recording" : "dot";
    statusElement.appendChild(dot);

    statusElement.appendChild(
        document.createTextNode(
            isRecording ? "Recording in progress" : "Ready to teach"
        )
    );

    startBtn.disabled = isRecording;
    stopBtn.disabled = !isRecording;
    saveBtn.disabled = isRecording || recordedSteps.length === 0;
}

async function getActiveTab() {
    const tabs = await chrome.tabs.query({
        active: true,
        currentWindow: true
    });

    if (!tabs.length || !tabs[0].id) {
        throw new Error("No active browser tab was found.");
    }

    return tabs[0];
}

async function sendRecorderCommand(command) {
    const tab = await getActiveTab();

    return chrome.tabs.sendMessage(tab.id, { command });
}

startBtn.addEventListener("click", async () => {
    try {
        const name = skillNameInput.value.trim();

        if (!name) {
            showMessage("Enter a name for your skill first.");
            skillNameInput.focus();
            return;
        }

        const response = await sendRecorderCommand("START_RECORDING");

        if (!response || !response.ok) {
            throw new Error(
                response?.error || "The recorder did not start."
            );
        }

        recordedSteps = [];
        await chrome.storage.local.set({
            jarvisSkillName: name,
            jarvisRecording: true,
            jarvisRecordedSteps: []
        });

        updateStatus(true);
        showMessage("Recording started. Demonstrate your task in Edge.");
    } catch (error) {
        showMessage(
            "Could not start recording. Reload the website tab and try again. "
            + error.message
        );
    }
});

stopBtn.addEventListener("click", async () => {
    try {
        const response = await sendRecorderCommand("STOP_RECORDING");

        if (!response || !response.ok) {
            throw new Error(
                response?.error || "The recorder could not stop."
            );
        }

        recordedSteps = Array.isArray(response.steps)
            ? response.steps
            : [];

        await chrome.storage.local.set({
            jarvisRecording: false,
            jarvisRecordedSteps: recordedSteps
        });

        updateStatus(false);
        showMessage(
            `Recording stopped. Captured ${recordedSteps.length} actions.`
        );
    } catch (error) {
        showMessage("Could not stop recording: " + error.message);
    }
});

saveBtn.addEventListener("click", async () => {
    try {
        const name = skillNameInput.value.trim();

        if (!name) {
            showMessage("Enter a skill name before saving.");
            return;
        }

        if (!recordedSteps.length) {
            showMessage("There are no recorded actions to save.");
            return;
        }

        await chrome.storage.local.set({
            jarvisSkillName: name,
            jarvisRecording: false,
            jarvisRecordedSteps: recordedSteps
        });

        showMessage(
            "Recording prepared locally. Connecting to your JARVIS Skill "
            + "Library will be implemented next."
        );

        saveBtn.disabled = true;
    } catch (error) {
        showMessage("Could not prepare the recording: " + error.message);
    }
});

async function restoreState() {
    const saved = await chrome.storage.local.get([
        "jarvisSkillName",
        "jarvisRecording",
        "jarvisRecordedSteps"
    ]);

    skillNameInput.value = saved.jarvisSkillName || "";
    recordedSteps = Array.isArray(saved.jarvisRecordedSteps)
        ? saved.jarvisRecordedSteps
        : [];

    // A popup closing must not imply that a browser recording is still active.
    // The recorder's actual state will be reconciled in a later step.
    updateStatus(false);

    if (recordedSteps.length) {
        showMessage(
            `${recordedSteps.length} recorded actions are stored locally.`
        );
    }
}

restoreState().catch(error => {
    showMessage("Could not restore extension state: " + error.message);
});