/* What a file picked in the browser becomes before it goes to the server: a
 * picture as one JPEG no wider than a chat sends (downscale), any other file as
 * it is (fileData). Shared by the chat and the Privacy settings' Try box, which
 * both show the model the same copy.
 */

/** The largest file a chat takes, and the largest the Try box of the Privacy
 *  settings will read: the server's own limit (MAX_BYTES in
 *  server/app/storage/attachments.py). */
const MAX_FILE = 20 * 1024 * 1024;

/** A name that says "picture", for the files whose type says nothing: a phone
 *  or a file manager gives an empty or a generic type as often as not, and a
 *  picture treated as a document would be read instead of covered. The server
 *  looks at the bytes anyway (picture_privacy.looks_like_picture). */
const PICTURE_NAME = /\.(png|jpe?g|gif|webp|bmp|tiff?|heic|heif|avif|ico)$/i;

/** Local vision models are slow on big pictures, and big bodies time out.
 *  Rejects a picture the browser cannot draw (HEIC): there is no preview of
 *  it to send.
 *  @param {Blob} file
 *  @param {number} maxSide
 *  @returns {Promise<string>} a data: URI */
function downscale(file, maxSide) {
    return new Promise((resolve, reject) => {
        const url = URL.createObjectURL(file);
        const image = new Image();
        image.onload = () => {
            URL.revokeObjectURL(url);
            const scale = Math.min(1, maxSide / Math.max(image.width, image.height));
            const canvas = document.createElement('canvas');
            canvas.width = Math.round(image.width * scale);
            canvas.height = Math.round(image.height * scale);
            canvas.getContext('2d').drawImage(image, 0, 0, canvas.width, canvas.height);
            resolve(canvas.toDataURL('image/jpeg', 0.85));
        };
        image.onerror = () => { URL.revokeObjectURL(url); reject(new Error('image decode failed')); };
        image.src = url;
    });
}

/** A file as it is, as a data: URI: the shape an attachment has on the wire,
 *  kept for the ones a browser cannot draw (a PDF, a sheet, a text file).
 *  @param {Blob} file
 *  @returns {Promise<string>} a data: URI */
function fileData(file) {
    return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(/** @type {string} */ (reader.result));
        reader.onerror = () => reject(reader.error || new Error('read error'));
        reader.readAsDataURL(file);
    });
}
