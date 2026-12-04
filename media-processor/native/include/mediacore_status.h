/* Status codes shared by the C core, the C++ engine and the public API. */
#ifndef MEDIACORE_STATUS_H
#define MEDIACORE_STATUS_H

enum {
    MP_OK                 =  0,
    MP_ERR_ARG            = -1, /* invalid argument                      */
    MP_ERR_NOMEM          = -2, /* out of memory                         */
    MP_ERR_IO             = -3, /* file could not be opened/read/written */
    MP_ERR_FORMAT         = -4, /* file is corrupt or has a bad header   */
    MP_ERR_UNSUPPORTED    = -5, /* format not handled by the C codecs    */
    MP_ERR_UNKNOWN_FILTER = -6, /* pipeline names a filter that is absent*/
    MP_ERR_PROCESS        = -7, /* ffmpeg/ffprobe failed or is missing   */
    MP_ERR_CANCELLED      = -8, /* the caller cancelled the operation    */
    MP_ERR_INTERNAL       = -9  /* unexpected internal error             */
};

#endif
