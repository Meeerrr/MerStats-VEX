import { createHandler } from "./handler.ts";

Deno.serve(createHandler(Deno.env.get("ROBOT_EVENTS_KEY") ?? ""));
