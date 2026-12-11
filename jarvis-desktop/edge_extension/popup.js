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

function sendBackgroundCommand(command, extra = {}) {
    return chrome.runtime.sendMessage({ command, ...extra });
}

startBtn.addEventListener("click", async () => {
    try {
        const name = skillNameInput.value.trim();

        if (!name) {
            showMessage("Enter a name for your skill first.");
            skillNameInput.focus();
            return;
        }

        const response = await sendBackgroundCommand("START_RECORDING", {
            skillName: name
        });

        if (!response?.ok) {
            throw new Error(response?.error || "Could not start recording.");
        }

        recordedSteps = [];
        updateStatus(true);
        showMessage("Recording started. Navigate between pages and demonstrate your task.");
    } catch (error) {
        updateStatus(false);
        showMessage("Could not start recording: " + error.message);
    }
});

stopBtn.addEventListener("click", async () => {
    try {
        const response = await sendBackgroundCommand("STOP_RECORDING");

        if (!response?.ok) {
            throw new Error(response?.error || "Could not stop recording.");
        }

        recordedSteps = Array.isArray(response.steps) ? response.steps : [];

        updateStatus(false);
        showMessage(`Recording stopped. Captured ${recordedSteps.length} actions.`);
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

        const saved = await chrome.storage.local.get([
            "jarvisRecording",
            "jarvisRecordedSteps"
        ]);

        if (saved.jarvisRecording) {
            showMessage("Stop recording before saving.");
            return;
        }

        recordedSteps = Array.isArray(saved.jarvisRecordedSteps)
            ? saved.jarvisRecordedSteps
            : [];

        if (!recordedSteps.length) {
            showMessage("There are no recorded actions to save.");
            updateStatus(false);
            return;
        }

        saveBtn.disabled = true;
        showMessage("Sending skill to Python JARVIS...");

        const response = await fetch("http://127.0.0.1:8000/skills", {
            method: "POST",
            headers: {
                "Content-Type": "application/json"
            },
            body: JSON.stringify({
                name,
                description: "Browser workflow recorded with JARVIS Teach Mode",
                steps: recordedSteps
            })
        });

        const result = await response.json().catch(() => ({}));

        if (!response.ok || !result.ok) {
            throw new Error(
                result.detail || `Python API returned HTTP ${response.status}`
            );
        }

        await chrome.storage.local.set({
            jarvisSkillName: name,
            jarvisRecordedSteps: recordedSteps,
            jarvisLastSavedSkill: name
        });

        showMessage(
            `Saved "${result.name}" to Python JARVIS Skill Library. ` +
            `${result.step_count} actions; status: ${result.status}.`
        );
    } catch (error) {
        showMessage(
            "Could not save to Python. Check that the JARVIS Skill API is running. " +
            error.message
        );
        saveBtn.disabled = false;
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

    updateStatus(Boolean(saved.jarvisRecording));

    if (saved.jarvisRecording) {
        showMessage("Recording is active. You can continue navigating.");
    } else if (recordedSteps.length) {
        showMessage(`${recordedSteps.length} recorded actions are stored locally.`);
    } else {
        showMessage("Ready to record a new skill.");
    }
}

chrome.storage.onChanged.addListener((changes, areaName) => {
    if (areaName !== "local") return;

    if (changes.jarvisRecording) {
        updateStatus(Boolean(changes.jarvisRecording.newValue));
    }

    if (changes.jarvisRecordedSteps) {
        recordedSteps = Array.isArray(changes.jarvisRecordedSteps.newValue)
            ? changes.jarvisRecordedSteps.newValue
            : [];

        saveBtn.disabled = recording || recordedSteps.length === 0;
    }
});

restoreState().catch(error => {
    showMessage("Could not restore extension state: " + error.message);
});
