package com.example.chat.model;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;

/** What the browser sends. Only the text: the sender is taken from the session, never from the client. */
public record IncomingMessage(@NotBlank @Size(max = 1000) String content) {
}
