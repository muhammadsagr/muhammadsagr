package com.example.chat.model;

import java.util.List;

/** Sent privately to a user after a successful join: their name plus the recent history. */
public record JoinResult(String username, List<ChatMessage> history) {
}
