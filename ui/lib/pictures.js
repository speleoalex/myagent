/* What a picture picked in the browser becomes before it goes to the server:
 * one JPEG no wider than a chat sends. Shared by the chat (an attached
 * picture) and the Privacy settings (the Try box), which both show the model
 * the same copy.
 */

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
