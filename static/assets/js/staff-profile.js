(() => {
    const input = document.getElementById('profile_picture');
    const preview = document.getElementById('profile-preview');
    const initials = document.getElementById('profile-initials');
    const error = document.getElementById('photo-error');
    const original = preview.getAttribute('src');
    let previewUrl;

    document.getElementById('change-photo').addEventListener('click', () => input.click());
    document.getElementById('remove-photo')?.addEventListener('submit', event => {
        if (!window.confirm('Remove your profile photo?')) event.preventDefault();
    });
    input.addEventListener('change', async () => {
        const file = input.files[0];
        URL.revokeObjectURL(previewUrl);
        error.textContent = '';
        preview.hidden = !original;
        initials.hidden = Boolean(original);
        if (original) preview.src = original;
        else preview.removeAttribute('src');
        if (!file) return;
        if (file.size > 2 * 1024 * 1024) {
            error.textContent = 'Choose a photo up to 2 MB.';
        } else if (!/^image\/(jpeg|png|webp)$/.test(file.type) || !/\.(jpe?g|png|webp)$/i.test(file.name)) {
            error.textContent = 'Choose a JPG, PNG or WebP photo.';
        } else {
            const image = new Image();
            image.src = previewUrl = URL.createObjectURL(file);
            try {
                await image.decode();
                if (input.files[0] !== file) return;
                preview.src = previewUrl;
                preview.hidden = false;
                initials.hidden = true;
                bootstrap.Tab.getOrCreateInstance(document.getElementById('personal-tab')).show();
                return;
            } catch {
                if (input.files[0] !== file) return;
                error.textContent = 'Choose a valid JPG, PNG or WebP photo.';
            }
        }
        input.value = '';
    });

    document.querySelectorAll('[data-eye]').forEach(button => {
        button.addEventListener('click', () => {
            const field = document.getElementById(button.dataset.eye);
            const show = field.type === 'password';
            field.type = show ? 'text' : 'password';
            button.setAttribute('aria-pressed', String(show));
            button.setAttribute('aria-label', (show ? 'Hide ' : 'Show ') + field.labels[0].textContent.toLowerCase());
            button.querySelector('i').className = show ? 'bi bi-eye-slash' : 'bi bi-eye';
        });
    });

    const password = document.getElementById('new_password');
    const confirm = document.getElementById('confirm_password');
    const strength = document.getElementById('strength');
    const hint = strength.textContent;
    function compare() {
        confirm.setCustomValidity(confirm.value && confirm.value !== password.value ? 'Passwords do not match.' : '');
    }
    password.addEventListener('input', () => {
        const length = password.value.length;
        strength.textContent = !length ? hint : length < 6 ? 'Too short. Use at least 6 characters.'
            : length < 15 ? 'For better strength, aim for 15 or more characters.' : 'Good length. Keep this password unique.';
        compare();
    });
    confirm.addEventListener('input', compare);
})();
