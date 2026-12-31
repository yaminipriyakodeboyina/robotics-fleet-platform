"use strict";

const byId = id => document.getElementById(id);
const el = (tag, className, text) => {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
};

const canvas = byId("fleet-map");
const ctx = canvas.getContext("2d");
const form = byId("mission-form");
const idInput = byId("mission-id");
const xInput = byId("target-x");
const yInput = byId("target-y");
const submitButton = byId("submit-mission");

let snapshot = null;
let connected = false;
let polling = false;
let submitting = false;
let mapView = null;

const palette = { online: "#50dbc4", assigned: "#68a8fe", offline: "#77899e", target: "#f6bd68" };

function statusTag(status) {
    return el("span", "status " + status.toLowerCase(), status);
}

function coord(value) {
    return Math.abs(value) >= 100000 ? value.toExponential(1) : Number(value.toFixed(1)).toString();
}

function position(item) {
    return `(${coord(item.x)}, ${coord(item.y)})`;
}

function draft() {
    if (!xInput.value.trim() || !yInput.value.trim()) return null;
    const x = xInput.valueAsNumber, y = yInput.valueAsNumber;
    return Number.isFinite(x) && Number.isFinite(y) ? {x, y} : null;
}

function setConnection(live) {
    connected = live;
    byId("connection").className = "connection " + (live ? "is-live" : "is-stale");
    byId("connection-label").textContent = live ? "API connected" : "Connection lost";
    submitButton.disabled = !live || submitting;
}

async function request(path, options = {}) {
    const abort = new AbortController();
    const timeout = setTimeout(() => abort.abort(), 5000);
    try {
        const response = await fetch(path, { ...options, cache: "no-store", signal: abort.signal });
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
        return data;
    } finally {
        clearTimeout(timeout);
    }
}

async function refresh() {
    if (polling) return;
    polling = true;
    try {
        snapshot = await request("/fleet");
        setConnection(true);
        byId("last-update").textContent = "Updated " + new Date().toLocaleTimeString();
        render();
    } catch (error) {
        setConnection(false);
        byId("last-update").textContent = snapshot ? "Showing last known data" : "Waiting for fleet API";
    } finally {
        polling = false;
    }
}

function render() {
    const { robots, missions, events } = snapshot;
    const online = robots.filter(robot => robot.connected);
    const active = missions.filter(m => m.status === "ASSIGNED").length;
    const queued = missions.filter(m => m.status === "QUEUED").length;
    byId("online-count").textContent = `${online.length}/${robots.length}`;
    byId("offline-count").textContent = `${robots.length - online.length} offline`;
    byId("active-count").textContent = active;
    byId("queued-count").textContent = `${queued} queued`;
    byId("completed-count").textContent = missions.filter(m => m.status === "COMPLETED").length;
    byId("battery-average").textContent = online.length
        ? `${Math.round(online.reduce((sum, r) => sum + r.battery, 0) / online.length)}%` : "—";

    const robotList = byId("robot-list");
    robotList.replaceChildren();
    for (const robot of robots) {
        const status = !robot.connected ? "OFFLINE" : robot.mission_id ? "ASSIGNED" : "ONLINE";
        const row = el("div", "robot-row");
        const name = el("div", "robot-name");
        name.append(el("i", `dot ${status === "ASSIGNED" ? "busy" : status.toLowerCase()}`), robot.robot_id);
        const battery = Math.max(0, Math.min(100, robot.battery));
        const bar = el("div", "battery-bar" + (battery < 20 ? " low" : ""));
        const fill = el("span");
        fill.style.width = `${battery}%`;
        bar.append(fill);
        row.append(name, statusTag(status),
            el("div", "robot-meta", `${position(robot)} · ${robot.mission_id || "Idle"}`),
            el("div", "battery-readout", `${battery.toFixed(0)}%`), bar);
        robotList.append(row);
    }
    if (!robots.length) robotList.append(el("p", "empty", "Waiting for robot telemetry."));

    const table = byId("mission-list");
    table.replaceChildren();
    byId("mission-count").textContent = `${missions.length} mission${missions.length === 1 ? "" : "s"}`;
    for (const mission of [...missions].reverse()) {
        const row = el("tr");
        for (const value of [mission.mission_id, position(mission), mission.robot_id || "—", mission.attempt]) {
            row.append(el("td", "", value));
        }
        const state = el("td");
        state.append(statusTag(mission.status));
        row.append(state);
        table.append(row);
    }
    if (!missions.length) {
        const row = el("tr"), cell = el("td", "empty", "No missions yet.");
        cell.colSpan = 5;
        row.append(cell);
        table.append(row);
    }

    const eventList = byId("event-list");
    eventList.replaceChildren();
    for (const event of [...events].reverse().slice(0, 12)) {
        const item = el("li");
        const color = event.kind.includes("OFFLINE") || event.kind.includes("REQUEUED") ? "offline"
            : event.kind.includes("ASSIGNED") ? "busy" : "online";
        const marker = el("i", "dot " + color);
        const description = el("div");
        const title = event.kind.toLowerCase().replaceAll("_", " ");
        const details = [event.mission_id, event.robot_id || event.previous_robot,
            event.attempt !== undefined ? `attempt ${event.attempt}` : null].filter(Boolean);
        description.append(el("strong", "", title[0].toUpperCase() + title.slice(1)),
            el("small", "", details.join(" · ")));
        if (event.recorded_at) {
            const time = el("small", "", new Date(event.recorded_at).toLocaleString());
            time.title = event.recorded_at;
            description.append(time);
        } else if (Number.isFinite(event.timestamp)) {
            const time = el("small", "", `Controller t=${event.timestamp.toFixed(1)} s`);
            time.title = "Seconds on the controller's monotonic clock";
            description.append(time);
        }
        item.append(marker, description);
        eventList.append(item);
    }
    if (!events.length) eventList.append(el("li", "empty", "Waiting for events."));
    drawMap();
}

function gridStep(range) {
    const raw = range / 7;
    const power = 10 ** Math.floor(Math.log10(raw));
    return Math.ceil(raw / power) * power;
}

// Use one scale for both axes so distances and directions remain consistent.
function drawMap() {
    const rect = canvas.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
    const w = rect.width, h = rect.height;
    if (!w || !h) return;
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
        canvas.width = Math.round(w * dpr);
        canvas.height = Math.round(h * dpr);
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);

    const robots = snapshot?.robots || [];
    const active = (snapshot?.missions || []).filter(m => m.status !== "COMPLETED");
    const target = draft();
    const points = [{x: 0, y: 0}, {x: 10, y: 10}, ...robots, ...active];
    if (target) points.push(target);
    const xs = points.map(p => p.x), ys = points.map(p => p.y);
    const xmin = Math.min(...xs), xmax = Math.max(...xs);
    const ymin = Math.min(...ys), ymax = Math.max(...ys);
    const spanX = Math.max(12, xmax - xmin) * 1.12;
    const spanY = Math.max(12, ymax - ymin) * 1.12;
    const left = 44, top = 20, pw = Math.max(1, w - 64), ph = Math.max(1, h - 60);
    const scale = Math.min(pw / spanX, ph / spanY);
    const lowX = xmin + (xmax - xmin) / 2 - pw / scale / 2;
    const lowY = ymin + (ymax - ymin) / 2 - ph / scale / 2;
    const highX = lowX + pw / scale, highY = lowY + ph / scale;
    if (!(scale > 0) || ![lowX, lowY, highX, highY].every(Number.isFinite)) {
        mapView = null;
        ctx.fillStyle = "#9cacc0";
        ctx.font = "12px sans-serif";
        ctx.fillText("Coordinate range is too large to display.", left, 42);
        return;
    }
    const sx = x => left + (x - lowX) * scale;
    const sy = y => top + ph - (y - lowY) * scale;
    mapView = {left, top, pw, ph, scale, lowX, lowY};
    const step = gridStep(Math.max(highX - lowX, highY - lowY));

    ctx.font = "11px system-ui, sans-serif";
    ctx.lineWidth = 1;
    ctx.strokeStyle = "#233548";
    ctx.fillStyle = "#91a4b9";
    ctx.textBaseline = "middle";
    function ticks(lo, hi, draw) {
        const first = Math.ceil(lo / step) * step;
        for (let i = 0; i < 40; i++) {
            const value = first + i * step;
            if (value > hi + step * 1e-6) break;
            draw(value);
        }
    }
    ticks(lowX, highX, value => {
        const x = sx(value);
        ctx.beginPath(); ctx.moveTo(x, top); ctx.lineTo(x, top + ph); ctx.stroke();
        ctx.textAlign = "center"; ctx.fillText(coord(value), x, top + ph + 15);
    });
    ticks(lowY, highY, value => {
        const y = sy(value);
        ctx.beginPath(); ctx.moveTo(left, y); ctx.lineTo(left + pw, y); ctx.stroke();
        ctx.textAlign = "right"; ctx.fillText(coord(value), left - 7, y);
    });
    ctx.strokeStyle = "#44566b";
    ctx.strokeRect(left, top, pw, ph);
    ctx.textAlign = "right"; ctx.fillText("X", left + pw, h - 9);
    ctx.textAlign = "left"; ctx.fillText("Y", 11, top - 8);

    // Draw pending and assigned mission destinations, with a line to their robot.
    for (const mission of active) {
        const robot = robots.find(r => r.robot_id === mission.robot_id);
        if (robot) {
            ctx.setLineDash([5, 5]);
            ctx.strokeStyle = palette.assigned;
            ctx.beginPath(); ctx.moveTo(sx(robot.x), sy(robot.y));
            ctx.lineTo(sx(mission.x), sy(mission.y)); ctx.stroke();
            ctx.setLineDash([]);
        }
        drawTarget(sx(mission.x), sy(mission.y), false);
    }
    if (target) drawTarget(sx(target.x), sy(target.y), true);

    for (const robot of robots) {
        const x = sx(robot.x), y = sy(robot.y);
        const color = !robot.connected ? palette.offline : robot.mission_id ? palette.assigned : palette.online;
        ctx.fillStyle = color + "24";
        ctx.beginPath(); ctx.arc(x, y, 15, 0, Math.PI * 2); ctx.fill();
        ctx.fillStyle = color;
        ctx.strokeStyle = "#0b1521";
        ctx.lineWidth = 2;
        ctx.beginPath(); ctx.arc(x, y, 8, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
        ctx.font = "600 12px system-ui, sans-serif";
        const labelWidth = ctx.measureText(robot.robot_id).width;
        const labelX = Math.max(left + 4, Math.min(x + 12, left + pw - labelWidth - 8));
        ctx.fillStyle = "#0b1521";
        ctx.fillRect(labelX - 3, y - 21, labelWidth + 6, 17);
        ctx.fillStyle = "#edf4fb";
        ctx.textAlign = "left";
        ctx.fillText(robot.robot_id, labelX, y - 12);
    }
}

function drawTarget(x, y, isDraft) {
    ctx.strokeStyle = palette.target;
    ctx.lineWidth = isDraft ? 1.5 : 2;
    if (isDraft) ctx.setLineDash([3, 3]);
    ctx.beginPath(); ctx.arc(x, y, 10, 0, Math.PI * 2); ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = palette.target;
    ctx.beginPath(); ctx.arc(x, y, 2.5, 0, Math.PI * 2); ctx.fill();
}

canvas.addEventListener("click", event => {
    if (!mapView) return;
    const rect = canvas.getBoundingClientRect();
    const {left, top, pw, ph, scale, lowX, lowY} = mapView;
    const px = event.clientX - rect.left, py = event.clientY - rect.top;
    if (px < left || px > left + pw || py < top || py > top + ph) return;
    xInput.value = (lowX + (px - left) / scale).toFixed(1);
    yInput.value = (lowY + (top + ph - py) / scale).toFixed(1);
    drawMap();
});
xInput.addEventListener("input", drawMap);
yInput.addEventListener("input", drawMap);
new ResizeObserver(drawMap).observe(canvas);

form.addEventListener("submit", async event => {
    event.preventDefault();
    if (!connected || submitting || !draft()) return;
    const feedback = byId("form-feedback");
    // Keep the generated ID in the form on error so a retry is idempotent.
    if (!idInput.value.trim()) {
        idInput.value = "web-" + (globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`);
    }
    const payload = {mission_id: idInput.value.trim(), ...draft()};
    submitting = true;
    submitButton.disabled = true;
    feedback.className = "feedback";
    feedback.textContent = "Submitting…";
    try {
        const mission = await request("/missions", {
            method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload),
        });
        feedback.className = "feedback success";
        feedback.textContent = `${mission.mission_id}: ${mission.status.toLowerCase()}.`;
        idInput.value = "";
        await refresh();
    } catch (error) {
        feedback.className = "feedback error";
        feedback.textContent = error.name === "AbortError"
            ? "Request timed out. Retry with the same mission ID." : error.message;
    } finally {
        submitting = false;
        submitButton.disabled = !connected;
    }
});

drawMap();
refresh();
setInterval(refresh, 1000);
