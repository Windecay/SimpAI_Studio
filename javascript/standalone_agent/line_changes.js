// Count inserted and deleted lines, not the difference in total file lengths.
// Limit work on generated files; an unavailable count is preferable to an estimate.
function lineChanges(before, after) {
    const lines = text => text.replace(/\r\n?/g, "\n").match(/[^\n]*\n|[^\n]+$/g) || [];
    if (before.length + after.length > 4 * 1024 * 1024) return null;
    const a = lines(before), b = lines(after);
    let start = 0, n = a.length, m = b.length;
    while (start < n && start < m && a[start] === b[start]) start++;
    while (n > start && m > start && a[n - 1] === b[m - 1]) { n--; m--; }
    n -= start;
    m -= start;
    if (!n || !m) return {added:m, removed:n};

    // Myers' furthest-reaching diagonal. Only the distance is needed; no edit
    // script, previous file contents or individual changed lines are retained.
    const limit = Math.min(n + m, 1200);
    const mid = limit + 1, reach = new Int32Array(2 * limit + 3);
    let budget = 2000000;
    for (let d = 0; d <= limit; d++) {
        for (let k = -d; k <= d; k += 2) {
            const i = mid + k;
            let x = k === -d || (k !== d && reach[i - 1] < reach[i + 1])
                ? reach[i + 1] : reach[i - 1] + 1;
            let y = x - k;
            while (x < n && y < m && a[start + x] === b[start + y]) {
                if (--budget < 0) return null;
                x++; y++;
            }
            reach[i] = x;
            if (x >= n && y >= m) return {added:(d + m - n) / 2, removed:(d + n - m) / 2};
        }
    }
    return null;
}
