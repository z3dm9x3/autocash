"""Buttons of a bot under a picture (D-BOT-10): the media send carries the reply markup, as a text send does."""

from __future__ import annotations

from typing import Any

from telethon.tl import functions, types

from autocash.core.telegram.telethon_client import TelethonClient

MARKUP = {"inline": [[{"text": "Участвовать", "url": "https://t.me/x"}], [{"text": "Утверждаем", "data": "ct:ok"}]]}


class FakeTelethon:
    def __init__(self) -> None:
        self.requests: list[Any] = []
        self.uploaded: list[tuple[Any, str]] = []
        self.as_file = False  # the message has a picture sent as a file

    async def get_input_entity(self, chat_id: int) -> Any:
        return types.InputPeerUser(user_id=chat_id, access_hash=0)

    async def get_messages(self, peer: Any, ids: int) -> Any:
        if self.as_file:
            document = types.Document(id=1, access_hash=2, file_reference=b"r", date=None, mime_type="image/png",
                                      size=3, dc_id=1,
                                      attributes=[types.DocumentAttributeFilename(file_name="1_RUCASH.png")])
            return types.Message(id=ids, peer_id=types.PeerUser(user_id=1), date=None, message="",
                                 media=types.MessageMediaDocument(document=document))
        photo = types.Photo(id=1, access_hash=2, file_reference=b"r", date=None, sizes=[], dc_id=1)
        return types.Message(id=ids, peer_id=types.PeerUser(user_id=1), date=None, message="",
                             media=types.MessageMediaPhoto(photo=photo))

    async def download_media(self, message: Any, file: Any) -> bytes:
        return b"png"

    async def upload_file(self, content: Any, file_name: str) -> Any:
        self.uploaded.append((content, file_name))
        return types.InputFile(id=1, parts=1, name=file_name, md5_checksum="")

    async def __call__(self, request: Any) -> Any:
        self.requests.append(request)
        return None


def adapter(fake: FakeTelethon) -> TelethonClient:
    client = TelethonClient.__new__(TelethonClient)
    client._client = fake
    client.account_id, client.kind = 8826131190, "bot"
    client.extra_call = None
    return client


async def test_a_picture_and_a_file_keep_their_buttons() -> None:
    fake = FakeTelethon()
    client = adapter(fake)
    await client._send(5, "привет", 1, None, False, raw=[], media_from=(5, 10), markup=MARKUP)
    await client._send(5, "файл", 2, None, False, file=("a.txt", "x"), markup=MARKUP)
    for request in fake.requests:
        assert isinstance(request, functions.messages.SendMediaRequest)
        rows = request.reply_markup.rows
        assert isinstance(rows[0].buttons[0], types.KeyboardButtonUrl)
        assert isinstance(rows[1].buttons[0], types.KeyboardButtonCallback)


async def test_a_picture_sent_as_a_file_goes_as_a_photo() -> None:
    """D-OBX-21: with `as_photo` the file is read and uploaded as a photo; without it, or for a photo, nothing is."""
    fake = FakeTelethon()
    client = adapter(fake)
    await client._send(5, "", 1, None, False, media_from=(5, 10), as_photo=True)
    assert not fake.uploaded
    fake.as_file = True
    await client._send(5, "", 2, None, False, media_from=(5, 10))
    await client._send(5, "", 3, None, False, media_from=(5, 10), as_photo=True)
    assert fake.uploaded == [(b"png", "1_RUCASH.png")]
    assert [type(r.media) for r in fake.requests] == [
        types.InputMediaPhoto, types.InputMediaDocument, types.InputMediaUploadedPhoto]
