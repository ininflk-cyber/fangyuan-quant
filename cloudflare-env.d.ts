declare namespace Cloudflare {
  interface Env {
    DB?: D1Database;
    BUCKET?: R2Bucket;
    QUANT_RESEARCH_URL?: string;
    QUANT_RESEARCH_TOKEN?: string;
  }
}
