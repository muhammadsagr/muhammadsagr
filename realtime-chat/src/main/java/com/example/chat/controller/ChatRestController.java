package com.example.chat.controller;

import com.example.chat.model.ChatMessage;
import com.example.chat.service.MessageHistory;
import com.example.chat.service.OnlineUserRegistry;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

/** Plain HTTP endpoints, handy for checking the server from a browser or curl. */
@RestController
@RequestMapping("/api")
public class ChatRestController {

    private final OnlineUserRegistry users;
    private final MessageHistory history;

    public ChatRestController(OnlineUserRegistry users, MessageHistory history) {
        this.users = users;
        this.history = history;
    }

    @GetMapping("/users")
    public List<String> onlineUsers() {
        return users.onlineUsers();
    }

    @GetMapping("/messages")
    public List<ChatMessage> recentMessages() {
        return history.recent();
    }
}
