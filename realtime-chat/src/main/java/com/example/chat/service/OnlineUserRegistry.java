package com.example.chat.service;

import org.springframework.stereotype.Service;

import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;
import java.util.concurrent.ConcurrentHashMap;

/**
 * Tracks who is online: one entry per WebSocket session.
 * Thread-safe, because many sessions join and leave at the same time.
 */
@Service
public class OnlineUserRegistry {

    private final Map<String, String> usernameBySession = new ConcurrentHashMap<>();
    /** Lower-cased names, so "Ali" and "ali" cannot both be online. */
    private final Map<String, String> sessionByName = new ConcurrentHashMap<>();

    /** Reserves the name atomically. Returns false if someone else already holds it. */
    public boolean register(String sessionId, String username) {
        String key = username.toLowerCase(Locale.ROOT);
        String holder = sessionByName.putIfAbsent(key, sessionId);
        if (holder != null && !holder.equals(sessionId)) {
            return false;
        }
        String previous = usernameBySession.put(sessionId, username);
        if (previous != null && !previous.equalsIgnoreCase(username)) {
            sessionByName.remove(previous.toLowerCase(Locale.ROOT), sessionId);
        }
        return true;
    }

    public Optional<String> remove(String sessionId) {
        String username = usernameBySession.remove(sessionId);
        if (username != null) {
            sessionByName.remove(username.toLowerCase(Locale.ROOT), sessionId);
        }
        return Optional.ofNullable(username);
    }

    public Optional<String> usernameOf(String sessionId) {
        return Optional.ofNullable(usernameBySession.get(sessionId));
    }

    public List<String> onlineUsers() {
        return usernameBySession.values().stream()
                .distinct()
                .sorted(String.CASE_INSENSITIVE_ORDER)
                .toList();
    }
}
