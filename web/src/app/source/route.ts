import { instance } from "@/lib/instance";

/** /source: this instance's source code (SOURCE_URL), as the AGPL asks
 * every page that people use over the network to offer. */
export async function GET() {
  const site = await instance();
  return Response.redirect(site.sourceUrl, 307);
}
