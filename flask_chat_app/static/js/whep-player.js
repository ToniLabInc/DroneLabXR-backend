/* WebRTC (WHEP) player for MediaMTX streams.
 *
 * - connects only when asked (the dashboard asks when the session's stream is live)
 * - sends a short-lived stream token (Authorization: Bearer) issued by the DLXR API
 * - low-latency playout (jitterBufferTarget / playoutDelayHint = 0)
 * - reconnects with backoff when the connection drops, closes the server-side
 *   WHEP session (DELETE) on stop so MediaMTX frees it immediately
 * - reports receive statistics measured by the browser (fps, bitrate, loss, RTT)
 */
(function () {
    'use strict';

    const ICE_GATHERING_TIMEOUT_MS = 2000;
    const DISCONNECTED_GRACE_MS = 4000;
    const STATS_INTERVAL_MS = 2000;
    const MAX_BACKOFF_MS = 15000;

    class WhepPlayer {
        constructor(video, { getEndpoint, onState, onStats }) {
            this.video = video;
            this.getEndpoint = getEndpoint;   // async () => ({ whep_url, token })
            this.onState = onState || (() => {});
            this.onStats = onStats || (() => {});
            this.pc = null;
            this.resourceUrl = null;
            this.running = false;
            this.retryTimer = null;
            this.statsTimer = null;
            this.disconnectTimer = null;
            this.backoff = 1000;
            this.lastStats = null;
        }

        start() {
            if (this.running) return;
            this.running = true;
            this.backoff = 1000;
            this._connect();
        }

        stop() {
            this.running = false;
            clearTimeout(this.retryTimer);
            this._teardown();
            this.video.srcObject = null;
            this.onState('stopped');
        }

        async _connect() {
            if (!this.running) return;
            this._teardown();
            this.onState('connecting');
            try {
                const { whep_url: whepUrl, token } = await this.getEndpoint();
                const pc = new RTCPeerConnection({ iceServers: [] });
                this.pc = pc;
                pc.addTransceiver('video', { direction: 'recvonly' });
                pc.addTransceiver('audio', { direction: 'recvonly' });
                pc.ontrack = (event) => {
                    const receiver = event.receiver;
                    if ('jitterBufferTarget' in receiver) receiver.jitterBufferTarget = 0;
                    if ('playoutDelayHint' in receiver) receiver.playoutDelayHint = 0;
                    if (event.track.kind === 'video') {
                        this.video.srcObject = event.streams[0] || new MediaStream([event.track]);
                    }
                };
                pc.onconnectionstatechange = () => this._onConnectionState(pc);

                await pc.setLocalDescription(await pc.createOffer());
                await this._waitForIceGathering(pc);

                const response = await fetch(whepUrl, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/sdp', Authorization: `Bearer ${token}` },
                    body: pc.localDescription.sdp,
                });
                if (response.status !== 201) {
                    throw new Error(`WHEP answer ${response.status}`);
                }
                const location = response.headers.get('Location');
                this.resourceUrl = location ? new URL(location, whepUrl).toString() : null;
                await pc.setRemoteDescription({ type: 'answer', sdp: await response.text() });
                this._startStats();
            } catch (err) {
                console.warn('[video] connection failed:', err.message || err);
                this._scheduleRetry();
            }
        }

        _waitForIceGathering(pc) {
            if (pc.iceGatheringState === 'complete') return Promise.resolve();
            return new Promise((resolve) => {
                const timer = setTimeout(resolve, ICE_GATHERING_TIMEOUT_MS);
                pc.addEventListener('icegatheringstatechange', () => {
                    if (pc.iceGatheringState === 'complete') {
                        clearTimeout(timer);
                        resolve();
                    }
                });
            });
        }

        _onConnectionState(pc) {
            if (pc !== this.pc) return;
            const state = pc.connectionState;
            clearTimeout(this.disconnectTimer);
            if (state === 'connected') {
                this.backoff = 1000;
                this.onState('playing');
            } else if (state === 'failed') {
                this._scheduleRetry();
            } else if (state === 'disconnected') {
                this.onState('reconnecting');
                this.disconnectTimer = setTimeout(() => this._scheduleRetry(), DISCONNECTED_GRACE_MS);
            }
        }

        _scheduleRetry() {
            if (!this.running) return;
            this._teardown();
            this.onState('reconnecting');
            clearTimeout(this.retryTimer);
            this.retryTimer = setTimeout(() => this._connect(), this.backoff);
            this.backoff = Math.min(this.backoff * 2, MAX_BACKOFF_MS);
        }

        _teardown() {
            clearInterval(this.statsTimer);
            clearTimeout(this.disconnectTimer);
            this.statsTimer = null;
            this.lastStats = null;
            if (this.pc) {
                this.pc.ontrack = null;
                this.pc.onconnectionstatechange = null;
                this.pc.close();
                this.pc = null;
            }
            if (this.resourceUrl) {
                fetch(this.resourceUrl, { method: 'DELETE' }).catch(() => {});
                this.resourceUrl = null;
            }
        }

        _startStats() {
            clearInterval(this.statsTimer);
            this.statsTimer = setInterval(() => this._collectStats(), STATS_INTERVAL_MS);
        }

        async _collectStats() {
            if (!this.pc) return;
            const report = await this.pc.getStats();
            let video = null;
            let rttMs = null;
            report.forEach((stat) => {
                if (stat.type === 'inbound-rtp' && stat.kind === 'video') video = stat;
                if (stat.type === 'candidate-pair' && stat.nominated && stat.currentRoundTripTime != null) {
                    rttMs = stat.currentRoundTripTime * 1000;
                }
            });
            if (!video) return;
            const now = video.timestamp;
            let kbps = null;
            let lossPct = null;
            if (this.lastStats) {
                const dt = (now - this.lastStats.timestamp) / 1000;
                if (dt > 0) kbps = ((video.bytesReceived - this.lastStats.bytesReceived) * 8) / dt / 1000;
                const lost = (video.packetsLost || 0) - (this.lastStats.packetsLost || 0);
                const received = (video.packetsReceived || 0) - (this.lastStats.packetsReceived || 0);
                if (lost + received > 0) lossPct = (100 * lost) / (lost + received);
            }
            this.lastStats = video;
            this.onStats({
                width: video.frameWidth || null,
                height: video.frameHeight || null,
                fps: video.framesPerSecond || null,
                kbps,
                lossPct,
                jitterMs: video.jitter != null ? video.jitter * 1000 : null,
                rttMs,
                codec: (report.get(video.codecId) || {}).mimeType || null,
            });
        }
    }

    window.WhepPlayer = WhepPlayer;
})();
