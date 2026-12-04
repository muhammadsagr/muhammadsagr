package com.example.chat;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.messaging.converter.MappingJackson2MessageConverter;
import org.springframework.messaging.simp.stomp.StompFrameHandler;
import org.springframework.messaging.simp.stomp.StompHeaders;
import org.springframework.messaging.simp.stomp.StompSession;
import org.springframework.messaging.simp.stomp.StompSessionHandlerAdapter;
import org.springframework.test.annotation.DirtiesContext;
import org.springframework.web.socket.client.standard.StandardWebSocketClient;
import org.springframework.web.socket.messaging.WebSocketStompClient;

import java.lang.reflect.Type;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.BlockingQueue;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;

import static org.assertj.core.api.Assertions.assertThat;

/** Starts the real server on a random port and talks to it like the browser does. */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
@DirtiesContext(classMode = DirtiesContext.ClassMode.AFTER_EACH_TEST_METHOD)
class ChatIntegrationTest {

    @LocalServerPort
    int port;

    private final ObjectMapper json = new ObjectMapper();
    private final List<StompSession> sessions = new ArrayList<>();

    @AfterEach
    void closeSessions() {
        sessions.forEach(s -> { if (s.isConnected()) s.disconnect(); });
    }

    /** One fake browser: a STOMP session plus a queue per subscription. */
    class TestUser {
        final StompSession session;
        final BlockingQueue<JsonNode> joined = new LinkedBlockingQueue<>();
        final BlockingQueue<JsonNode> errors = new LinkedBlockingQueue<>();
        final BlockingQueue<JsonNode> publicMessages = new LinkedBlockingQueue<>();
        final BlockingQueue<JsonNode> users = new LinkedBlockingQueue<>();
        final BlockingQueue<JsonNode> typing = new LinkedBlockingQueue<>();

        TestUser() throws Exception {
            WebSocketStompClient client = new WebSocketStompClient(new StandardWebSocketClient());
            client.setMessageConverter(new MappingJackson2MessageConverter());
            session = client.connectAsync("ws://localhost:" + port + "/ws", new StompSessionHandlerAdapter() {})
                    .get(5, TimeUnit.SECONDS);
            sessions.add(session);
            subscribe("/user/queue/joined", joined);
            subscribe("/user/queue/errors", errors);
            subscribe("/topic/public", publicMessages);
            subscribe("/topic/users", users);
            subscribe("/topic/typing", typing);
            Thread.sleep(150); // let the subscriptions reach the server before sending
        }

        private void subscribe(String destination, BlockingQueue<JsonNode> queue) {
            session.subscribe(destination, new StompFrameHandler() {
                @Override
                public Type getPayloadType(StompHeaders headers) {
                    return JsonNode.class;
                }

                @Override
                public void handleFrame(StompHeaders headers, Object payload) {
                    queue.add((JsonNode) payload);
                }
            });
        }

        void send(String destination, String jsonBody) {
            try {
                session.send(destination, json.readTree(jsonBody));
            } catch (Exception e) {
                throw new IllegalStateException(e);
            }
        }

        void join(String name) {
            send("/app/chat.join", "{\"username\":\"" + name + "\"}");
        }
    }

    private static JsonNode next(BlockingQueue<JsonNode> queue) throws InterruptedException {
        JsonNode node = queue.poll(5, TimeUnit.SECONDS);
        assertThat(node).as("expected a message within 5 seconds").isNotNull();
        return node;
    }

    /** Skips JOIN/LEAVE events until a CHAT message arrives. */
    private static JsonNode nextChat(BlockingQueue<JsonNode> queue) throws InterruptedException {
        while (true) {
            JsonNode node = next(queue);
            if ("CHAT".equals(node.get("type").asText())) return node;
        }
    }

    @Test
    void messageFromOneUserReachesEveryone() throws Exception {
        TestUser ali = new TestUser();
        ali.join("علي");
        assertThat(next(ali.joined).get("username").asText()).isEqualTo("علي");

        TestUser sara = new TestUser();
        sara.join("سارة");
        JsonNode saraJoin = next(sara.joined);
        // Sara gets the history, which already contains Ali's JOIN.
        assertThat(saraJoin.get("history")).anyMatch(m -> m.get("sender").asText().equals("علي"));

        ali.send("/app/chat.send", "{\"content\":\"  السلام عليكم  \"}");

        JsonNode atSara = nextChat(sara.publicMessages);
        assertThat(atSara.get("sender").asText()).isEqualTo("علي");
        assertThat(atSara.get("content").asText()).isEqualTo("السلام عليكم");
        assertThat(atSara.get("timestamp").asText()).isNotBlank();

        JsonNode atAli = nextChat(ali.publicMessages);
        assertThat(atAli.get("id").asText()).isEqualTo(atSara.get("id").asText());
    }

    @Test
    void onlineListUpdatesOnJoinAndLeave() throws Exception {
        TestUser ali = new TestUser();
        ali.join("Ali");
        assertThat(next(ali.users).toString()).isEqualTo("[\"Ali\"]");

        TestUser sara = new TestUser();
        sara.join("Sara");
        assertThat(next(ali.users).toString()).isEqualTo("[\"Ali\",\"Sara\"]");

        sara.session.disconnect();
        assertThat(next(ali.users).toString()).isEqualTo("[\"Ali\"]");

        JsonNode leave;
        do {
            leave = next(ali.publicMessages);
        } while (!"LEAVE".equals(leave.get("type").asText()));
        assertThat(leave.get("sender").asText()).isEqualTo("Sara");
    }

    @Test
    void takenNameIsRefusedPrivately() throws Exception {
        TestUser first = new TestUser();
        first.join("Omar");
        next(first.joined);

        TestUser second = new TestUser();
        second.join("omar"); // same name, different case
        assertThat(next(second.errors).get("code").asText()).isEqualTo("NAME_TAKEN");
        assertThat(second.joined.poll(500, TimeUnit.MILLISECONDS)).isNull();
        assertThat(first.errors.poll(300, TimeUnit.MILLISECONDS)).as("error goes to the sender only").isNull();
    }

    @Test
    void invalidNameAndEmptyMessageAreRejected() throws Exception {
        TestUser user = new TestUser();
        user.join("<b>x</b>");
        assertThat(next(user.errors).get("code").asText()).isEqualTo("INVALID_NAME");

        user.send("/app/chat.send", "{\"content\":\"hello\"}");
        assertThat(next(user.errors).get("code").asText()).isEqualTo("NOT_JOINED");

        user.join("Mona");
        next(user.joined);
        user.send("/app/chat.send", "{\"content\":\"   \"}");
        assertThat(next(user.errors).get("code").asText()).isEqualTo("INVALID_MESSAGE");
        user.send("/app/chat.send", "{\"content\":\"" + "a".repeat(1001) + "\"}");
        assertThat(next(user.errors).get("code").asText()).isEqualTo("INVALID_MESSAGE");
    }

    @Test
    void typingIndicatorUsesServerSideName() throws Exception {
        TestUser ali = new TestUser();
        ali.join("Ali");
        next(ali.joined);

        TestUser sara = new TestUser();
        sara.join("Sara");
        next(sara.joined);

        // The client cannot fake another user's name: only "typing" is read from it.
        sara.send("/app/chat.typing", "{\"typing\":true,\"username\":\"Ali\"}");
        JsonNode event = next(ali.typing);
        assertThat(event.get("username").asText()).isEqualTo("Sara");
        assertThat(event.get("typing").asBoolean()).isTrue();
    }
}
