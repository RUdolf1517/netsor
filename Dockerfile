FROM rust:1.88-bookworm AS build
WORKDIR /build
ADD target/codec-src.tar codec/
RUN cargo build --manifest-path codec/Cargo.toml --target-dir /build/target/shachofen --release --locked -p shachofen-cli --features v2-draft
COPY Cargo.toml Cargo.lock ./
COPY src/ src/
COPY migrations/ migrations/
RUN cargo build --release --locked

FROM python:3.12-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends libcairo2 ca-certificates coreutils && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY --from=build /build/target/shachofen/release/shachofen /build/target/release/netsor-engine /usr/local/bin/
COPY bot/ bot/
ENV PYTHONDONTWRITEBYTECODE=1
USER 10001:10001
CMD ["python", "-m", "bot.main"]
