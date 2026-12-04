package com.example.chat.service;

import com.example.chat.model.ChatMessage;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

import java.util.ArrayDeque;
import java.util.Deque;
import java.util.List;

/** Keeps the last N messages in memory so newcomers see recent conversation. */
@Service
public class MessageHistory {

    private final int capacity;
    private final Deque<ChatMessage> messages = new ArrayDeque<>();

    public MessageHistory(@Value("${chat.history-size:50}") int capacity) {
        this.capacity = capacity;
    }

    public synchronized void add(ChatMessage message) {
        messages.addLast(message);
        while (messages.size() > capacity) {
            messages.removeFirst();
        }
    }

    public synchronized List<ChatMessage> recent() {
        return List.copyOf(messages);
    }
}
