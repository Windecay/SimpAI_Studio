// The launcher can choose a different loopback port on every start.
(() => {
    const system = matchMedia("(prefers-color-scheme: dark)");
    let mode = "system";
    try {
        mode = document.cookie.match(/(?:^|;\s*)simpai_agent_theme=(light|dark|system)(?:;|$)/)?.[1] || mode;
    } catch { /* The page can still change appearance with storage disabled. */ }
    function apply() {
        document.documentElement.dataset.theme = mode === "system" ? (system.matches ? "dark" : "light") : mode;
        for (const button of document.querySelectorAll("#appearance button")) {
            button.setAttribute("aria-pressed", String(mode === button.dataset.mode));
        }
    }
    apply();
    system.addEventListener("change", apply);
    document.addEventListener("DOMContentLoaded", () => {
        apply();
        for (const button of document.querySelectorAll("#appearance button")) {
            button.onclick = () => {
                mode = button.dataset.mode;
                apply();
                try {
                    document.cookie = `simpai_agent_theme=${mode}; Path=/; Max-Age=31536000; SameSite=Strict`;
                } catch { /* Session only. */ }
            };
        }
    });
})();
