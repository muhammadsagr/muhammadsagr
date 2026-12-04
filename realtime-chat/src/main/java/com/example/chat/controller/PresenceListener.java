package com.example.chat.controller;

import com.example.chat.model.MessageType;
import com.example.chat.service.ChatService;
import com.example.chat.service.OnlineUserRegistry;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.context.event.EventListener;
import org.springframework.stereotype.Component;
import org.springframework.web.socket.messaging.SessionDisconnectEvent;

/** When a browser disconnects (tab closed, network lost), tell everyone that user left. */
@Component
public class PresenceListener {

    private static final Logger log = LoggerFactory.getLogger(PresenceListener.class);

    private final OnlineUserRegistry users;
    private final ChatService chat;

    public PresenceListener(OnlineUserRegistry users, ChatService chat) {
        this.users = users;
        this.chat = chat;
    }

    @EventListener
    public void onDisconnect(SessionDisconnectEvent event) {
        users.remove(event.getSessionId()).ifPresent(name -> {
            log.info("{} left the chat", name);
            chat.broadcastTyping(name, false);
            chat.broadcast(MessageType.LEAVE, name, null);
            chat.broadcastOnlineUsers();
        });
    }
}
