import { connection } from "next/server";

/** Where Sentinel's source lives. Anyone running a modified copy for others
 * sets SOURCE_URL to their own repository, as the AGPL asks. */
export const UPSTREAM_SOURCE = "https://github.com/AlzyWelzy/sentinel";

export type Instance = {
  /** The app's own address, for example https://sentinel.example.com. */
  appUrl: string;
  appHost: string;
  /** Where install.sh and the agent binaries are served. */
  downloadUrl: string;
  /** The host agents push to. */
  ingestHost: string;
  /** Who runs this instance, shown in the terms and privacy policy. */
  operator: string;
  contactEmail: string | null;
  sourceUrl: string;
};

function host(url: string): string {
  try {
    return new URL(url).host;
  } catch {
    return url;
  }
}

/** This deployment's own addresses, read at request time from the same
 * settings the API uses, so one web image serves any installation. Calling
 * it makes the page render on the server for each request. */
export async function instance(): Promise<Instance> {
  await connection();
  const env = process.env;
  const appUrl = (env.PUBLIC_APP_URL ?? "http://localhost:3000").replace(/\/+$/, "");
  const ingestUrl = env.PUBLIC_INGEST_URL ?? "http://localhost:8090";
  const contact = env.CONTACT_EMAIL?.trim();
  return {
    appUrl,
    appHost: host(appUrl),
    downloadUrl: (env.PUBLIC_DOWNLOAD_URL ?? "http://localhost:8010").replace(/\/+$/, ""),
    ingestHost: host(ingestUrl),
    operator: env.OPERATOR_NAME?.trim() || `the operator of ${host(appUrl)}`,
    contactEmail: contact ? contact : null,
    sourceUrl: env.SOURCE_URL?.trim() || UPSTREAM_SOURCE,
  };
}
