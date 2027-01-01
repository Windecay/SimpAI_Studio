/* Live chart of MAGI-2 · Create Experts Profile: what was measured so far, layer by layer. All numbers come from the run. */

export const PROFILE_CHART_HEIGHT = 188;
const FIRST = 2, LAYERS = 36; // the layers with experts
const C = { text: "#dce6ff", muted: "#8ea3d8", line: "#293854", style: "#4fe3ce", other: "#ff9a6b" };

export function createProfileChart() {
    const host = document.createElement("div");
    host.style.cssText = `display:none;margin-top:8px;height:${PROFILE_CHART_HEIGHT - 8}px`;
    const canvas = document.createElement("canvas");
    canvas.style.cssText = "display:block;width:100%;height:100%";
    canvas.setAttribute("role", "img");
    canvas.setAttribute("aria-label", "Share of the work of neurons that prefer each look, for every layer");
    host.append(canvas);
    let layers = {}, last = null;

    function draw() {
        const width = canvas.clientWidth, height = canvas.clientHeight;
        if (!width || !height) return;
        const ratio = window.devicePixelRatio || 1;
        canvas.width = width * ratio;
        canvas.height = height * ratio;
        const g = canvas.getContext("2d");
        g.scale(ratio, ratio);
        g.textBaseline = "top";
        g.font = "600 11px system-ui";
        g.fillStyle = C.text;
        g.fillText("What the profile learned so far", 0, 0);
        g.font = "10px system-ui";
        const legend = (x, color, text) => {
            g.fillStyle = color;
            g.fillRect(x, 19, 8, 8);
            g.fillStyle = C.muted;
            g.fillText(text, x + 12, 17);
            return x + 24 + g.measureText(text).width;
        };
        legend(legend(0, C.style, "work of neurons that prefer your style"), C.other, "the other look");

        const top = 36, bottom = height - 30, middle = (top + bottom) / 2, slot = width / LAYERS;
        const all = Object.values(layers);
        const most = Math.max(0.1, ...all.map((l) => Math.max(l.style, l.other)));
        const scale = (bottom - top) / 2 / most;
        g.strokeStyle = C.line;
        g.beginPath();
        g.moveTo(0, middle);
        g.lineTo(width, middle);
        g.stroke();
        for (const [li, l] of Object.entries(layers)) {
            const x = (li - FIRST) * slot + 1, w = Math.max(2, slot - 2);
            g.globalAlpha = last && Number(li) === last.layer ? 1 : 0.75;
            g.fillStyle = C.style;
            g.fillRect(x, middle - 1 - l.style * scale, w, l.style * scale);
            g.fillStyle = C.other;
            g.fillRect(x, middle + 1, w, l.other * scale);
        }
        g.globalAlpha = 1;
        g.fillStyle = C.muted;
        g.fillText(`layer ${FIRST + 1}`, 0, bottom + 3);
        const end = `layer ${FIRST + LAYERS}`;
        g.fillText(end, width - g.measureText(end).width, bottom + 3);
        if (last) {
            const mean = all.reduce((sum, l) => sum + l.style, 0) / all.length;
            g.fillStyle = C.text;
            g.fillText(`Layer ${last.layer + 1}: ${(last.style * 100).toFixed(0)}% your style, ${(last.other * 100).toFixed(0)}% the other look · all layers: ${(mean * 100).toFixed(0)}% your style`, 0, bottom + 17);
        }
    }

    return {
        host,
        height: () => (host.style.display === "none" ? 0 : PROFILE_CHART_HEIGHT),
        /** Returns whether the panel has to grow. */
        receive(data) {
            const opened = host.style.display === "none";
            host.style.display = "";
            if (data.reset) {
                layers = {};
                last = null;
            } else {
                layers[data.layer] = data;
                last = data;
            }
            requestAnimationFrame(draw);
            return opened;
        },
    };
}
