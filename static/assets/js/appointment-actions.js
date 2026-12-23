let pendingAppointmentAction = null;
const confirmAppointmentModal = document.getElementById('confirmAppointmentModal');
const rejectAppointmentModal = document.getElementById('rejectAppointmentModal');
const rejectReason = document.getElementById('appointmentRejectReason');
const getConfirmModal = () => confirmAppointmentModal && window.bootstrap
    ? window.bootstrap.Modal.getOrCreateInstance(confirmAppointmentModal) : null;
const getRejectModal = () => rejectAppointmentModal && window.bootstrap
    ? window.bootstrap.Modal.getOrCreateInstance(rejectAppointmentModal) : null;

function appointmentToast(icon, title) {
    if (!window.Swal) {
        window.alert(title);
        return Promise.resolve();
    }
    return Swal.fire({ toast: true, position: 'top-end', icon, title, showConfirmButton: false, timer: 2500, timerProgressBar: true });
}

function sendAppointmentAction(url, action, reason = '') {
    const body = action === 'reject' ? new URLSearchParams({ cancellation_reason: reason }) : new URLSearchParams();
    return fetch(url, {
        method: 'POST',
        headers: {
            'X-CSRFToken': document.querySelector('[name=csrfmiddlewaretoken]').value,
            'X-Requested-With': 'XMLHttpRequest',
            'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8'
        },
        body
    }).then(async response => {
        const data = await response.json();
        if (!response.ok || !data.success) throw new Error(data.error || 'Could not update appointment.');
        return data;
    }).then(data => {
        appointmentToast('success', action === 'confirm' ? 'Appointment confirmed.' : 'Appointment rejected.')
            .then(() => window.location.reload());
        return data;
    }).catch(error => {
        appointmentToast('error', error.message || 'Could not update appointment.');
        throw error;
    });
}

document.addEventListener('click', event => {
    const confirmButton = event.target.closest('[data-confirm-appointment]');
    if (confirmButton) {
        event.preventDefault();
        pendingAppointmentAction = confirmButton.dataset.url;
        getConfirmModal()?.show();
        return;
    }
    const rejectButton = event.target.closest('[data-reject-appointment]');
    if (rejectButton) {
        event.preventDefault();
        pendingAppointmentAction = rejectButton.dataset.url;
        rejectReason.value = '';
        rejectReason.classList.remove('is-invalid');
        getRejectModal()?.show();
    }
});

document.getElementById('confirmAppointmentSubmit')?.addEventListener('click', event => {
    event.preventDefault();
    if (!pendingAppointmentAction) return;
    getConfirmModal()?.hide();
    sendAppointmentAction(pendingAppointmentAction, 'confirm').catch(() => {});
});

document.getElementById('rejectAppointmentSubmit')?.addEventListener('click', event => {
    event.preventDefault();
    const reason = rejectReason.value.trim();
    if (reason.length < 5) {
        rejectReason.classList.add('is-invalid');
        rejectReason.focus();
        return;
    }
    rejectReason.classList.remove('is-invalid');
    getRejectModal()?.hide();
    if (pendingAppointmentAction) sendAppointmentAction(pendingAppointmentAction, 'reject', reason).catch(() => {});
});
