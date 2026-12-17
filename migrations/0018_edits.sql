-- An edit publishes the versions we received, without forging a deletion.
CREATE INDEX event_work ON entries(retry) WHERE pending IS NOT NULL AND event IS NOT NULL;
