import asyncio
import json
from unittest.mock import AsyncMock
from pymax.formatting.markdown import Formatter
from app.news import News, Settings, format_post, PUBLICATION_LINKS


def test_footer_links_labels_and_order_without_photo():
    data={'ai_title':'Заголовок','summary':'Краткий пересказ.','photo_author':'Не выводить без фотографии','hashtags':['#Россия','#ЧАО']}
    text=format_post(data,'https://example.org/news.html',photo_attached=False)
    plain,elements=Formatter.format_markdown(text)
    assert '📸' not in plain and 'Фото:' not in plain
    assert 'МК на Чукотке в MAX | ТГ | ВК' in plain
    assert plain.endswith('Обратная связь с редакцией')
    assert plain.index('Подробности на сайте:')<plain.index('МК на Чукотке в MAX')<plain.index('#Россия #ЧАО')<plain.index('Обратная связь с редакцией')
    labels={}
    encoded=plain.encode('utf-16-le')
    for element in elements:
        if element.type=='LINK':
            label=encoded[element.from_*2:(element.from_+element.length)*2].decode('utf-16-le')
            labels[label]=element.attributes.url
    assert labels=={'МК на Чукотке':'https://example.org/news.html','MAX':PUBLICATION_LINKS['max'],'ТГ':PUBLICATION_LINKS['telegram'],'ВК':PUBLICATION_LINKS['vk'],'Обратная связь с редакцией':PUBLICATION_LINKS['feedback']}


def test_photo_credit_is_conditional_but_footer_always_present():
    data={'ai_title':'Заголовок','summary':'Пересказ','photo_author':'Автор фото'}
    with_photo=format_post(data,'https://example.org/a.html',photo_attached=True)
    without_photo=format_post(data,'https://example.org/a.html',photo_attached=False)
    assert with_photo.startswith('**Заголовок**\n\nПересказ\n\n📸 Фото: Автор фото\n\nПодробности на сайте:')
    assert 'Фото:' not in without_photo
    for text in (with_photo,without_photo):
        assert all(url in text for url in PUBLICATION_LINKS.values())


def test_text_only_news_do_not_fetch_or_credit_a_photo(tmp_path):
    async def run():
        n=News(tmp_path)
        n.put('settings',Settings(enabled=True,photos_allowed=True).model_dump())
        data={'ai_title':'Новость без фото','summary':'Краткий пересказ','image':'','photo_author':'Старая подпись'}
        n.db.execute("INSERT INTO articles VALUES (1,'https://example.org/a.html',?,'draft',0,NULL)",(json.dumps(data),))
        n.db.execute("INSERT INTO destinations VALUES (123,'Канал',1,1)");n.db.commit()
        n.request=AsyncMock(side_effect=AssertionError('No photo should be loaded'))
        n.send=AsyncMock(return_value={'id':'text-post'})
        await n.publish(1,[123])
        n.send.assert_awaited_once()
        assert n.send.call_args.args[2] is None
        assert 'Фото:' not in n.send.call_args.args[1]
        assert PUBLICATION_LINKS['feedback'] in n.send.call_args.args[1]
        n.request.assert_not_awaited()
        await n.close()
    asyncio.run(run())


def test_empty_image_download_does_not_add_photo_credit(tmp_path):
    async def run():
        n=News(tmp_path)
        n.put('settings',Settings(enabled=True,photos_allowed=True).model_dump())
        data={'ai_title':'Новость','summary':'Пересказ','image':'https://example.org/empty.jpg','photo_author':'Автор'}
        n.db.execute("INSERT INTO articles VALUES (1,'https://example.org/a.html',?,'draft',0,NULL)",(json.dumps(data),))
        n.db.execute("INSERT INTO destinations VALUES (123,'Канал',1,1)");n.db.commit()
        n.request=AsyncMock(return_value=b'')
        n.send=AsyncMock(return_value={'id':'text-only'})
        await n.publish(1,[123])
        assert 'Фото:' not in n.send.call_args.args[1]
        assert not n.send.call_args.args[2]
        await n.close()
    asyncio.run(run())
