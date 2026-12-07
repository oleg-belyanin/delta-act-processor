import secrets


def token(nbytes: int = 48) -> str:
    return secrets.token_urlsafe(nbytes)


if __name__ == "__main__":
    print("POSTGRES_PASSWORD=" + token(24))
    print("JWT_SECRET_KEY=" + token(64))
    print("API_KEY=" + token(48))
    print("ADMIN_PASSWORD=" + token(12))
