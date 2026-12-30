// Where the interface at Hostinger finds the backend: this folder. api.php passes /py-amend/api on to Railway, whose address is in that file.
// The browser then needs only pykara.ai. Do not put the Railway address here: some browsers and extensions block requests to another website.
window.APP_CONFIG = { apiUrl: '/py-amend', isRelayed: true };
