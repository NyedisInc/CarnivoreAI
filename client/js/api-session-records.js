
extendPrototype(API, {
    _archiveQuery(confirmName, choice) {
        const parts = [];
        if (confirmName) parts.push('confirm_name=' + encodeURIComponent(confirmName));
        if (choice) parts.push('lead_choice=' + encodeURIComponent(choice));
        return parts.length ? '?' + parts.join('&') : '';
    },

    async renameSession(sessionId, newName) {
        return await this.call(
            `/sessions/${encodeURIComponent(sessionId)}/name`,
            {
                method: 'PATCH',
                body: { new_name: newName },
            }
        );
    },

    async setSessionUnread(tmuxName, unread) {
        return await this.call(
            `/sessions/${encodeURIComponent(tmuxName)}/unread`,
            {
                method: 'PATCH',
                body: { unread: !!unread },
            }
        );
    },

    /* the current session */
    async detachSession(sessionId = null) {
        const q = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : '';
        return await this.call(`/sessions/detach${q}`, {
            method: 'POST'
        });
    },

    async listAttachableSessions(options) {
        return await this._listingRead('attachable', '/sessions/attachable', options);
    },

    async listRecentSessions(includeArchived = false) {
        return await this.call(
            includeArchived
                ? '/sessions/recent?include_archived=true'
                : '/sessions/recent'
        );
    },

    async listSessionRecords(options) {
        return await this._listingRead('records', '/sessions/records', options);
    },

    async listSessionCompanions(options) {
        return await this._listingRead('companions', '/sessions/companions', options);
    },

    async listArchivedSessionRecords() {
        return await this.call('/sessions/records?archived_only=true');
    },

    async sleepSession(sessionUuid) {
        return await this.call(
            `/sessions/${encodeURIComponent(sessionUuid)}/sleep`,
            { method: 'POST' }
        );
    },

    async wakeSession(sessionUuid, agentType, account, startFresh) {
        const init = { method: 'POST' };
        const body = {};
        if (agentType) body.agent_type = agentType;
        if (account && account.accountId) {
            body.account_id = account.accountId;
            body.account_pinned = account.pinned === true;
        }
        if (startFresh === true) body.start_fresh = true;
        if (Object.keys(body).length) init.body = body;
        return await this.call(
            `/sessions/${encodeURIComponent(sessionUuid)}/wake`,
            init
        );
    },

    async killAsleepSession(sessionUuid) {
        return await this._lastSessionSafe((choice) => this._leaderSafe((confirmName) => this.call(
            `/sessions/${encodeURIComponent(sessionUuid)}/asleep${this._archiveQuery(confirmName, choice)}`,
            { method: 'DELETE' }
        )));
    },

    /* could not be reached */
    async deleteSessionRecord(sessionUuid, leadChoice) {
        const run = (choice) => this._leaderSafe((confirmName) => this.call(
            `/sessions/records/${encodeURIComponent(sessionUuid)}${this._archiveQuery(confirmName, choice)}`,
            { method: 'DELETE' }
        ));
        return leadChoice ? await run(leadChoice) : await this._lastSessionSafe(run);
    },
}, 'api-session-records.js');
