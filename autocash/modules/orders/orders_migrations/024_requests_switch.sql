-- orders: the switch /rq on|off of the requests to players (customer 2026-12-21, D-ORDERS-29). The first rollout
-- (D-ORDERS-28) took requests on every order; the requests left `waiting` from it are closed (no reaction is touched:
-- the 🕊 that may stay on a message is not taken away). From now a request is taken only while /rq is on, only for an
-- order first seen since it was turned on (the switch lives in the registry of the core, `switches`, D-CORE-1).
UPDATE orders_requests SET status = 'done', closed_at = now() WHERE status = 'waiting';
