package com.example.chat.model;

import java.time.Instant;

/** A message as broadcast by the server. Built only on the server, so sender and time can be trusted. */
public record ChatMessage(String id, MessageType type, String sender, String content, Instant timestamp) {
}
