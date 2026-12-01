// Answers Samsung TVs' clock request (GET /openapi/timesync) like
// time.samsungcloudsolution.com: Unix time in ms, int64 little-endian, twice.
function timesync(r) {
    var ms = Date.now();
    var b = Buffer.alloc(16);
    b.writeUIntLE(ms, 0, 6);   // ms fits in 6 bytes until the year 10889
    b.writeUIntLE(ms, 8, 6);
    r.headersOut["Content-Type"] = "application/octet-stream";
    r.headersOut["Cache-Control"] = "no-cache";
    r.return(200, b);
}
export default { timesync };
