/**
 * Lightweight Server-Sent Events (SSE) parser for authenticated fetch streams.
 * Works identically with POST /api/chat/stream and GET /api/orders/{id}/stream
 * while preserving custom `Authorization: Bearer <token>` headers.
 */
export interface ParsedSSEEvent {
  event: string;
  data: string;
  id?: string;
}

export async function consumeSSEStream(
  response: Response,
  onEvent: (evt: ParsedSSEEvent) => void,
  signal?: AbortSignal
): Promise<void> {
  if (!response.body) {
    throw new Error("Response stream body is empty.");
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  const flushBlock = (rawBlock: string) => {
    const lines = rawBlock.split(/\r?\n/);
    let eventName = "message";
    let eventId: string | undefined;
    const dataLines: string[] = [];

    for (const line of lines) {
      if (!line || line.startsWith(":")) continue; // Comment / keepalive
      const colonIdx = line.indexOf(":");
      const field = colonIdx === -1 ? line : line.slice(0, colonIdx);
      const value =
        colonIdx === -1 ? "" : line.slice(colonIdx + 1).replace(/^ /, "");

      if (field === "event") {
        eventName = value || "message";
      } else if (field === "data") {
        dataLines.push(value);
      } else if (field === "id") {
        eventId = value;
      }
    }

    if (dataLines.length > 0) {
      onEvent({
        event: eventName,
        data: dataLines.join("\n"),
        id: eventId,
      });
    }
  };

  try {
    while (true) {
      if (signal?.aborted) break;
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      let sepIdx = buffer.search(/\r?\n\r?\n/);
      while (sepIdx !== -1) {
        const match = buffer.slice(sepIdx).match(/^\r?\n\r?\n/);
        const sepLen = match ? match[0].length : 2;
        const block = buffer.slice(0, sepIdx);
        buffer = buffer.slice(sepIdx + sepLen);
        if (block.trim()) flushBlock(block);
        sepIdx = buffer.search(/\r?\n\r?\n/);
      }
    }
    if (buffer.trim()) flushBlock(buffer);
  } finally {
    try {
      reader.releaseLock();
    } catch {
      // Ignore already released
    }
  }
}
