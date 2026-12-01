document.querySelectorAll('.archive-stats .stat-number[data-count]').forEach(number => {
    const target = Number.parseFloat(number.dataset.count);
    if (!Number.isFinite(target) || target === 0) return;

    const decimals = Number.parseInt(number.dataset.decimals || '0', 10);
    const prefix = number.dataset.prefix || '';
    const formatter = new Intl.NumberFormat('en-US', {
        minimumFractionDigits: decimals,
        maximumFractionDigits: decimals,
    });
    const duration = 800;
    const start = performance.now();

    function update(now) {
        const progress = Math.min((now - start) / duration, 1);
        number.textContent = prefix + formatter.format(target * progress);
        if (progress < 1) requestAnimationFrame(update);
    }

    requestAnimationFrame(update);
});
