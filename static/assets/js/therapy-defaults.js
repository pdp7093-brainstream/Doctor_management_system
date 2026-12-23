(() => {
    const billing = document.getElementById('default-billing');
    const fields = document.getElementById('package-fields');

    function syncPackageFields() {
        fields.hidden = fields.disabled = billing.value !== 'package';
    }

    billing.addEventListener('change', syncPackageFields);
    window.addEventListener('pageshow', syncPackageFields);
    syncPackageFields();
})();
