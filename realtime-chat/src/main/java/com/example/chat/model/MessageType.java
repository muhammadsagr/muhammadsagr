package com.example.chat.model;

public enum MessageType {
    CHAT,   // a normal message written by a user
    JOIN,   // a user entered the room
    LEAVE   // a user left (closed the tab or lost connection)
}
