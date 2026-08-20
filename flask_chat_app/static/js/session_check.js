// Real-time session checker
setInterval(() => {
    fetch('/api/check-session').then(res => {
        if (res.status === 401) {
            const overlay = document.getElementById('session-overlay');
            if (overlay) {
                overlay.classList.remove('hidden');
                overlay.classList.add('flex');
            }
        }
    }).catch(err => console.log('Session check error', err));
}, 30000); // Check every 30 seconds (reduced from 5s to cut request load)
