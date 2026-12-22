CREATE TABLE volleyball_uploader.discovery_scans (
    channel TEXT NOT NULL,
    folder TEXT NOT NULL,
    manifest TEXT NOT NULL,
    stable BOOLEAN NOT NULL DEFAULT false,
    PRIMARY KEY(channel,folder)
);
