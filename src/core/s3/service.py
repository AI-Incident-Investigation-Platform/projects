from uuid import UUID

from botocore.auth import S3SigV4QueryAuth
from botocore.awsrequest import AWSRequest
from botocore.credentials import Credentials

from src.core.config import cfg
from src.core.s3.client import S3Client
from src.core.s3.dto import StoredObject


class S3Service:
    def __init__(self, client: S3Client) -> None:
        self._client = client

    @staticmethod
    def avatar_url(project_id: UUID, avatar_id: UUID | None) -> str | None:
        if avatar_id is None:
            return None
        s3 = cfg.s3
        base = s3.public_endpoint.rstrip("/")
        url = f"{base}/{s3.bucket}/projects/{project_id}/{avatar_id}"
        request = AWSRequest(method="GET", url=url)
        credentials = Credentials(s3.access_key, s3.secret_key)
        S3SigV4QueryAuth(credentials, "s3", s3.region, expires=300).add_auth(request)
        return str(request.url)

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        await self._client.put_object(key, data, content_type)

    async def get(self, key: str) -> StoredObject | None:
        """Объект по ключу; нет такого — None."""
        stored = await self._client.get_object(key)
        if stored is None:
            return None
        data, content_type = stored
        return StoredObject(data=data, content_type=content_type)

    async def list_page(self, prefix: str, after: str) -> list[str]:
        return await self._client.list_page(prefix, after)

    async def delete(self, key: str) -> None:
        """Удаляет объект; удаление отсутствующего — не ошибка."""
        await self._client.delete_object(key)
