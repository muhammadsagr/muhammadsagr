package com.example.chat.controller;

import com.example.chat.model.ErrorMessage;
import com.example.chat.model.IncomingMessage;
import com.example.chat.model.JoinRequest;
import com.example.chat.model.JoinResult;
import com.example.chat.model.MessageType;
import com.example.chat.model.TypingRequest;
import com.example.chat.service.ChatService;
import com.example.chat.service.MessageHistory;
import com.example.chat.service.OnlineUserRegistry;
import jakarta.validation.Valid;
import org.springframework.messaging.handler.annotation.MessageExceptionHandler;
import org.springframework.messaging.handler.annotation.MessageMapping;
import org.springframework.messaging.handler.annotation.Payload;
import org.springframework.messaging.handler.annotation.support.MethodArgumentNotValidException;
import org.springframework.messaging.simp.SimpMessageHeaderAccessor;
import org.springframework.messaging.simp.annotation.SendToUser;
import org.springframework.stereotype.Controller;

import java.util.Optional;
import java.util.regex.Pattern;

/**
 * Receives STOMP messages the browser sends to /app/... .
 * Every reply that belongs to one person only goes to /user/queue/...;
 * everything else is broadcast through ChatService.
 */
@Controller
public class ChatController {

    /** Letters of any language (Arabic included), digits, space, _ and -; 2 to 20 characters. */
    private static final Pattern VALID_NAME = Pattern.compile("[\\p{L}\\p{N}_\\- ]{2,20}");

    private final ChatService chat;
    private final OnlineUserRegistry users;
    private final MessageHistory history;

    public ChatController(ChatService chat, OnlineUserRegistry users, MessageHistory history) {
        this.chat = chat;
        this.users = users;
        this.history = history;
    }

    @MessageMapping("/chat.join")
    @SendToUser("/queue/joined")
    public JoinResult join(@Payload JoinRequest request, SimpMessageHeaderAccessor headers) {
        String name = request.username() == null ? "" : request.username().strip().replaceAll("\\s+", " ");
        if (!VALID_NAME.matcher(name).matches()) {
            throw new ChatException("INVALID_NAME", "الاسم يجب أن يكون من 2 إلى 20 حرفاً (حروف وأرقام فقط)");
        }
        String sessionId = headers.getSessionId();
        if (users.usernameOf(sessionId).isPresent()) {
            throw new ChatException("ALREADY_JOINED", "أنت داخل الغرفة بالفعل");
        }
        if (!users.register(sessionId, name)) {
            throw new ChatException("NAME_TAKEN", "هذا الاسم مستخدم حالياً، اختر اسماً آخر");
        }
        // Read the history before announcing the join, so the newcomer does not get it twice.
        JoinResult result = new JoinResult(name, history.recent());
        chat.broadcast(MessageType.JOIN, name, null);
        chat.broadcastOnlineUsers();
        return result;
    }

    @MessageMapping("/chat.send")
    public void send(@Valid @Payload IncomingMessage message, SimpMessageHeaderAccessor headers) {
        String sender = requireJoined(headers);
        chat.broadcast(MessageType.CHAT, sender, message.content().strip());
        chat.broadcastTyping(sender, false);
    }

    @MessageMapping("/chat.typing")
    public void typing(@Payload TypingRequest request, SimpMessageHeaderAccessor headers) {
        Optional<String> sender = users.usernameOf(headers.getSessionId());
        sender.ifPresent(name -> chat.broadcastTyping(name, request.typing()));
    }

    private String requireJoined(SimpMessageHeaderAccessor headers) {
        return users.usernameOf(headers.getSessionId())
                .orElseThrow(() -> new ChatException("NOT_JOINED", "ادخل الغرفة أولاً"));
    }

    // ---- errors go back privately to the sender only ----

    @MessageExceptionHandler
    @SendToUser(destinations = "/queue/errors", broadcast = false)
    public ErrorMessage onChatError(ChatException e) {
        return new ErrorMessage(e.code(), e.getMessage());
    }

    @MessageExceptionHandler
    @SendToUser(destinations = "/queue/errors", broadcast = false)
    public ErrorMessage onInvalidMessage(MethodArgumentNotValidException e) {
        return new ErrorMessage("INVALID_MESSAGE", "الرسالة فارغة أو أطول من 1000 حرف");
    }

    public static class ChatException extends RuntimeException {
        private final String code;

        public ChatException(String code, String message) {
            super(message);
            this.code = code;
        }

        public String code() {
            return code;
        }
    }
}
