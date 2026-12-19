package vn.securevote.data;

import java.io.IOException;

public final class ApiException extends IOException {
    private static final long serialVersionUID = 1L;

    public final int status;
    public final String code;

    ApiException(int status, String code, String message) {
        super(message);
        this.status = status;
        this.code = code;
    }
}
