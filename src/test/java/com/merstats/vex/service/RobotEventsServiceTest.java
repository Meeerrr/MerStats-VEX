package com.merstats.vex.service;

import com.merstats.vex.model.SeasonRanking;
import com.merstats.vex.model.SkillsRanking;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

import java.io.IOException;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.function.Function;
import java.util.stream.Collectors;
import java.util.stream.IntStream;

import static org.junit.jupiter.api.Assertions.*;

/** Runs the real service against a local fake of the VEX API and Supabase. */
public class RobotEventsServiceTest {

    private HttpServer server;
    private String url;
    private RobotEventsService service;
    private HttpExchange lastRequest;
    private int status = 200;
    private Function<URI, String> responder = uri -> "{\"data\":[]}";

    @BeforeEach
    public void startServer() throws IOException {
        server = HttpServer.create(new InetSocketAddress(InetAddress.getLoopbackAddress(), 0), 0);
        server.createContext("/", exchange -> {
            lastRequest = exchange;
            byte[] body = responder.apply(exchange.getRequestURI()).getBytes(StandardCharsets.UTF_8);
            exchange.sendResponseHeaders(status, body.length);
            exchange.getResponseBody().write(body);
            exchange.close();
        });
        server.start();
        url = "http://" + server.getAddress().getAddress().getHostAddress() + ":" + server.getAddress().getPort();
        service = new RobotEventsService("vex-key", url, url, "publishable");
    }

    @AfterEach
    public void stopServer() {
        server.stop(0);
    }

    private static int param(URI uri, String name) {
        for (String pair : uri.getQuery().split("&")) {
            if (pair.startsWith(name + "=")) return Integer.parseInt(pair.substring(name.length() + 1));
        }
        throw new IllegalArgumentException(name + " missing in " + uri);
    }

    @Test
    public void leaderboardIsNotCutOffAtOneThousandTeams() throws Exception {
        int totalTeams = 2500;
        responder = uri -> {
            int offset = param(uri, "offset");
            return IntStream.range(offset, Math.min(offset + 1000, totalTeams))
                    .mapToObj(i -> "{\"team_id\":\"T" + i + "\",\"elo_score\":1500}")
                    .collect(Collectors.joining(",", "[", "]"));
        };

        List<SeasonRanking> leaderboard = service.getGlobalLeaderboard(204);

        assertEquals(totalTeams, leaderboard.size());
        assertEquals("T2499", leaderboard.get(2499).getTeamNumber());
    }

    @Test
    public void skillsAreReadFromEveryPage() throws Exception {
        responder = uri -> "{\"data\":[{\"type\":\"driver\",\"score\":" + param(uri, "page") + "}],\"meta\":{\"last_page\":3}}";

        List<SkillsRanking> skills = service.getSkillsByTeamId(1);

        assertEquals(List.of(1, 2, 3), skills.stream().map(SkillsRanking::getScore).collect(Collectors.toList()));
    }

    @Test
    public void eventMatchesAreReadFromEveryPage() throws Exception {
        responder = uri -> {
            String path = uri.getPath();
            if (path.equals("/events")) return "{\"data\":[{\"id\":1,\"divisions\":[{\"id\":1}]}]}";
            if (path.endsWith("/rankings")) return "{\"data\":[{\"team\":{\"name\":\"A\"}},{\"team\":{\"name\":\"B\"}}]}";
            // B wins the only match, which is on the second page
            String match = "{\"alliances\":[{\"color\":\"red\",\"score\":10,\"teams\":[{\"team\":{\"name\":\"A\"}}]},"
                    + "{\"color\":\"blue\",\"score\":30,\"teams\":[{\"team\":{\"name\":\"B\"}}]}]}";
            return "{\"data\":[" + (param(uri, "page") == 2 ? match : "") + "],\"meta\":{\"last_page\":2}}";
        };

        List<SeasonRanking> ranking = service.getEventTrueRank("RE-V5RC-26-0001");

        assertEquals("B", ranking.get(0).getTeamNumber());
        assertEquals(30.0, ranking.get(0).getOpr(), 0.001);
    }

    @Test
    public void rejectedKeyIsAnErrorAndNotAMissingTeam() {
        status = 401;
        IOException error = assertThrows(IOException.class, () -> service.getTeamByNumber("229V"));
        assertTrue(error.getMessage().contains("401"));
    }

    @Test
    public void unknownOrOddlyTypedTeamIsSimplyNotFound() throws Exception {
        assertNull(service.getTeamByNumber("229 V&x"));
    }

    @Test
    public void withoutVexKeyRequestsGoThroughTheProxy() throws Exception {
        for (String missingKey : new String[]{null, ""}) {
            new RobotEventsService(missingKey, "http://unused.invalid", url, "publishable").getTeamByNumber("229V");

            assertEquals("/functions/v1/vex-api/teams", lastRequest.getRequestURI().getPath());
            assertEquals("publishable", lastRequest.getRequestHeaders().getFirst("apikey"));
            assertNull(lastRequest.getRequestHeaders().getFirst("Authorization"));
        }
    }

    @Test
    public void withVexKeyRequestsGoDirectlyToVex() throws Exception {
        service.getTeamByNumber("229V");

        assertEquals("/teams", lastRequest.getRequestURI().getPath());
        assertEquals("Bearer vex-key", lastRequest.getRequestHeaders().getFirst("Authorization"));
    }

    @Test
    public void unknownEventIsEmpty() throws Exception {
        assertTrue(service.getEventTrueRank("RE-V5RC-26-9999").isEmpty());
    }
}
