package com.example.chat.service;

import com.example.chat.model.ChatMessage;
import com.example.chat.model.MessageType;
import com.example.chat.model.TypingEvent;
import org.springframework.messaging.simp.SimpMessagingTemplate;
import org.springframework.stereotype.Service;

import java.time.Instant;
import java.util.UUID;

/** Builds messages and broadcasts them to every connected browser. */
@Service
public class ChatService {

    public static final String PUBLIC_TOPIC = "/topic/public";
    public static final String USERS_TOPIC = "/topic/users";
    public static final String TYPING_TOPIC = "/topic/typing";

    private final SimpMessagingTemplate broker;
    private final MessageHistory history;
    private final OnlineUserRegistry users;

    public ChatService(SimpMessagingTemplate broker, MessageHistory history, OnlineUserRegistry users) {
        this.broker = broker;
        this.history = history;
        this.users = users;
    }

    public ChatMessage broadcast(MessageType type, String sender, String content) {
        ChatMessage message = new ChatMessage(UUID.randomUUID().toString(), type, sender, content, Instant.now());
        history.add(message);
        broker.convertAndSend(PUBLIC_TOPIC, message);
        return message;
    }

    public void broadcastOnlineUsers() {
        broker.convertAndSend(USERS_TOPIC, users.onlineUsers());
    }

    public void broadcastTyping(String username, boolean typing) {
        broker.convertAndSend(TYPING_TOPIC, new TypingEvent(username, typing));
    }
}
