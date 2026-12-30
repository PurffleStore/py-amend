<?php
declare(strict_types=1);

/*
 * Passes /py-amend/api/... on to the backend at Railway. For the browser everything then comes from one address:
 * no cross-site (CORS) checks, and no third-party cookie that Safari and others would block.
 * .htaccess sends the requests here. Uploads come as plain bytes (relay.interceptor.ts), because PHP would unpack a form.
 */

const BACKEND = 'https://py-amend-production.up.railway.app';
const SESSION_COOKIE = 'formera_session';          // SESSION_COOKIE in backend/app/auth.py; other cookies of pykara.ai stay here
const METHODS = ['GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE'];
const REQUEST_HEADERS = ['Accept', 'Origin', 'Range', 'If-None-Match', 'If-Modified-Since', 'If-Range', 'Training-Key'];
const RESPONSE_HEADERS = ['content-type', 'content-length', 'content-disposition', 'content-range', 'accept-ranges', 'cache-control', 'etag', 'last-modified', 'retry-after'];
const FORM_TYPE = '~^multipart/form-data;\s*boundary=[\w\'()+,./:=? "-]+$~D';
const CONNECT_SECONDS = 15;
const TOTAL_SECONDS = 330;          // Railway itself ends a silent request after 5 minutes

ini_set('display_errors', '0');          // problems go to the log, not to visitors
ini_set('zlib.output_compression', '0');
header_remove('X-Powered-By');

function refuse(int $status, string $code, string $message): never
{
    http_response_code($status);
    header('Content-Type: application/json');
    header('Cache-Control: no-store');
    echo json_encode(['error' => ['code' => $code, 'message' => $message]]);
    exit;
}

/** The session cookie as the browser needs it here: below this folder, and only for this website. */
function cookie_for_this_site(string $cookie, string $folder): string
{
    $cookie = preg_replace('~;\s*path=/api(?=;|$)~i', "; Path=$folder/api", $cookie);
    return preg_replace('~;\s*samesite=\w+~i', '; SameSite=Strict', $cookie);
}

$folder = rtrim(str_replace('\\', '/', dirname($_SERVER['SCRIPT_NAME'])), '/');
$address = $_SERVER['REQUEST_URI'];
$path = (string) strtok($address, '?');
if (!str_starts_with($path, "$folder/api/") || preg_match('~(^|[/\\\\])\.\.([/\\\\]|$)~', rawurldecode($path))) {
    refuse(404, 'not_found', 'This address does not exist.');
}
$method = $_SERVER['REQUEST_METHOD'];
if (!in_array($method, METHODS, true)) {
    refuse(405, 'method_not_allowed', 'This request is not possible here.');
}

$headers = ['Expect:'];          // empty: curl must not wait for "100 Continue" before an upload
foreach (REQUEST_HEADERS as $name) {
    $value = $_SERVER['HTTP_' . strtoupper(str_replace('-', '_', $name))] ?? '';
    if ($value !== '') {
        $headers[] = "$name: $value";
    }
}
// Taken from the header itself, because $_COOKIE has decoded values.
if (preg_match('~(?:^|;\s*)(' . SESSION_COOKIE . '=[^;]*)~', $_SERVER['HTTP_COOKIE'] ?? '', $found)) {
    $headers[] = "Cookie: $found[1]";
}

$request = curl_init(BACKEND . substr($address, strlen($folder)));
$options = [
    CURLOPT_CUSTOMREQUEST => $method,
    CURLOPT_FOLLOWLOCATION => false,
    CURLOPT_CONNECTTIMEOUT => CONNECT_SECONDS,
    CURLOPT_TIMEOUT => TOTAL_SECONDS,
];

if ($method === 'HEAD') {
    $options[CURLOPT_NOBODY] = true;
} elseif ($method !== 'GET') {
    $type = $_SERVER['CONTENT_TYPE'] ?? '';
    if (stripos($type, 'multipart/') === 0) {          // PHP has already taken the files out, so nothing is left to pass on
        refuse(415, 'relay_needs_bytes', 'Please reload the page and try again.');
    }
    $formType = $_SERVER['HTTP_X_BODY_TYPE'] ?? '';
    if ($formType !== '') {
        if (!preg_match(FORM_TYPE, $formType)) {
            refuse(400, 'invalid_body_type', 'This upload cannot be read.');
        }
        $type = $formType;
    }
    $headers[] = "Content-Type: $type";
    $options[CURLOPT_UPLOAD] = true;          // streams the body, so a large PDF does not fill the memory
    $options[CURLOPT_INFILE] = fopen('php://input', 'rb');
    $options[CURLOPT_INFILESIZE] = (int) ($_SERVER['CONTENT_LENGTH'] ?? 0);
}
$options[CURLOPT_HTTPHEADER] = $headers;

$options[CURLOPT_HEADERFUNCTION] = function ($_, string $line) use ($folder): int {
    static $isFinal = false;
    if (preg_match('~^HTTP/\S+ (\d{3})~', $line, $status)) {
        $isFinal = (int) $status[1] >= 200;          // 1xx comes before the real answer
        if ($isFinal) {
            http_response_code((int) $status[1]);
        }
    } elseif ($isFinal && str_contains($line, ':')) {
        [$name, $value] = explode(':', trim($line), 2);
        $value = trim($value);
        if (strcasecmp($name, 'set-cookie') === 0) {
            header('Set-Cookie: ' . cookie_for_this_site($value, $folder), false);
        } elseif (in_array(strtolower($name), RESPONSE_HEADERS, true)) {
            header("$name: $value");
        }
    }
    return strlen($line);
};
$options[CURLOPT_WRITEFUNCTION] = function ($_, string $part): int {
    echo $part;
    flush();
    return strlen($part);
};

set_time_limit(0);
while (ob_get_level() > 0) {
    ob_end_clean();          // downloads go straight through
}
header('Cache-Control: no-store');          // answers belong to one person; the backend can say otherwise
curl_setopt_array($request, $options);
if (curl_exec($request) === false) {
    error_log('py-amend relay: ' . curl_error($request));
    if (!headers_sent()) {
        header_remove('Content-Length');
        header_remove('Content-Disposition');
        $isLate = curl_errno($request) === CURLE_OPERATION_TIMEDOUT;
        refuse($isLate ? 504 : 502, 'backend_unreachable', 'The application does not answer at the moment. Please try again in a minute.');
    }
}
