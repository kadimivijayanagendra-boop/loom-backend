"""End-to-end checks. Starts all apps with fresh data and reserves the standard ports."""
from io import BytesIO
from openpyxl import Workbook, load_workbook
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from uuid import uuid4
import json
import os
import re
import subprocess
import sys
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from run import STOREFRONT, commands

STORE = 'http://127.0.0.1:5173'
STUDIO = 'http://127.0.0.1:8090'
CATALOG = 'http://127.0.0.1:8081'
CART = 'http://127.0.0.1:8082'
ORDERS = 'http://127.0.0.1:8083'
CUSTOMER = {'name': 'Test Shopper', 'email': 'shopper@example.com', 'address': '12 Oak Lane, Hyderabad 500001'}


def request(url, method='GET', value=None, status=200, **headers):
    data = json.dumps(value).encode() if value is not None else None
    req = Request(url, data=data, method=method, headers={'Content-Type': 'application/json', **headers})
    try:
        response = urlopen(req, timeout=20)
    except HTTPError as exc:
        response = exc
    with response:
        body = response.read()
        assert response.code == status, f'{method} {url}: wanted {status}, got {response.code} {body[:700]}'
        if 'application/json' in response.headers.get('Content-Type', ''):
            return json.loads(body)
        return body


def ready(url):
    deadline = monotonic() + 40
    while monotonic() < deadline:
        try:
            with urlopen(url, timeout=1) as response:
                if response.status == 200:
                    return
        except (URLError, TimeoutError):
            sleep(.3)
    raise AssertionError(f'{url} did not become ready')


class Stack:
    def __init__(self, data):
        self.data = Path(data)
        self.processes = {}
        self.specs = {name: (argv, cwd) for name, argv, cwd in commands()}
        self.env = {**os.environ, 'LOOM_DATA_DIR': str(self.data), 'LOOM_WRITE_KEY': 'test-upload',
                    'LOOM_SERVICE_KEY': 'test-internal', 'LOOM_ADMIN_PASSWORD': 'test-studio'}

    def start(self, name):
        argv, cwd = self.specs[name]
        with (self.data / f'{name}.log').open('ab') as log:
            self.processes[name] = subprocess.Popen(argv, cwd=cwd, env=self.env, stdout=log, stderr=log)

    def stop(self, name):
        process = self.processes.pop(name)
        if process.poll() is None:
            process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


@contextmanager
def running(data):
    stack = Stack(data)
    try:
        for base in (STORE, STUDIO, CATALOG, CART, ORDERS):
            try:
                urlopen(base, timeout=1).close()
            except HTTPError:
                raise AssertionError(f'Port in use at {base}')
            except URLError:
                continue
            raise AssertionError(f'Port in use at {base}')
        for name in stack.specs:
            stack.start(name)
        for url in (STORE, STUDIO, CATALOG+'/api/products', CART+'/api/carts/'+str(uuid4()),
                    ORDERS+'/api/orders/'+str(uuid4())):
            ready(url)
        yield stack
    except Exception:
        for log in stack.data.glob('*.log'):
            print(f'\n{log.name}\n' + '\n'.join(log.read_text(errors='replace').splitlines()[-10:]))
        raise
    finally:
        for name in reversed(tuple(stack.processes)):
            stack.stop(name)


def browser_tests():
    with sync_playwright() as driver:
        browser_path = os.environ.get('LOOM_CHROMIUM')
        browser = driver.chromium.launch(executable_path=browser_path)
        page = browser.new_page(viewport={'width': 1440, 'height': 1000})
        page.set_default_timeout(10000)
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.goto(STORE)
        expect(page.locator('.product')).to_have_count(6)
        expect(page.locator('.hero-image')).to_be_visible()
        assert page.locator('.hero-image').evaluate('image => image.complete && image.naturalWidth > 0')
        page.get_by_role('button', name='Explore the collection').click()
        page.get_by_role('navigation').get_by_role('button', name='Lighting').click()
        expect(page.locator('.product')).to_have_count(1)
        page.get_by_role('button', name='All pieces').click()
        page.get_by_label('Search products').fill('xyzzy')
        expect(page.get_by_text('No pieces match your search.')).to_be_visible()
        page.get_by_label('Search products').fill('')
        page.get_by_label('Sort products').select_option('low')
        expect(page.locator('.product h3').first).to_have_text('Linen Cushion')
        page.get_by_label('Sort products').select_option('high')
        expect(page.locator('.product h3').first).to_have_text('Haven Sofa')
        page.get_by_role('button', name='View Haven Sofa').click()
        expect(page.get_by_text('12 available')).to_be_visible()
        page.get_by_role('button', name='Add to bag', exact=True).click()
        expect(page.get_by_role('status')).to_contain_text('added to your bag')
        page.keyboard.press('Escape')
        page.get_by_role('button', name='Add Halo Table Lamp to bag').click()
        expect(page.get_by_role('button', name='Bag, 2 items')).to_be_visible()
        page.reload()
        page.get_by_role('button', name='Bag, 2 items').click()
        page.get_by_role('button', name='Increase Haven Sofa quantity').click()
        expect(page.get_by_text('₹73,497')).to_be_visible()
        page.get_by_role('button', name='Decrease Haven Sofa quantity').click()
        expect(page.get_by_text('₹38,498')).to_be_visible()
        page.locator('.bag-line').filter(has_text='Halo Table Lamp').get_by_role('button', name='Remove').click()
        expect(page.locator('.bag-line')).to_have_count(1)
        page.get_by_role('button', name='Continue to checkout').click()
        page.get_by_role('button', name='Place order').click()
        expect(page.get_by_role('heading', name='Checkout')).to_be_visible()
        assert page.locator('[name=name]').evaluate('field => !field.validity.valid')
        for name, value in CUSTOMER.items():
            page.locator(f'[name={name}]').fill(value)
        page.get_by_role('button', name='Place order').click()
        expect(page.get_by_role('heading', name='Order confirmed')).to_be_visible(timeout=15000)
        expect(page.get_by_text('Thank you, Test Shopper.')).to_be_visible()
        page.get_by_role('button', name='View your orders').click()
        expect(page.get_by_text('1 × Haven Sofa')).to_be_visible()
        page.keyboard.press('Escape')
        expect(page.get_by_role('button', name='Bag, 0 items')).to_be_visible()
        page.reload()
        page.get_by_role('button', name='Orders', exact=True).click()
        expect(page.get_by_text('1 × Haven Sofa')).to_be_visible()
        assert request(CATALOG+'/api/products/haven-sofa')['stock'] == 11
        assert not errors, errors
        print('PASS desktop browse, filters, search, sorting, product details, cart persistence, checkout and history')

        studio = browser.new_page(viewport={'width': 1200, 'height': 900})
        studio.goto(STUDIO)
        assert studio.request.post(STUDIO+'/products', form={}).status == 403
        assert studio.request.post(STUDIO, form={'password': 'test-studio'}).status == 400
        studio.get_by_label('Studio password').fill('wrong')
        studio.get_by_role('button', name='Sign in').click()
        expect(studio.get_by_role('alert')).to_have_text('Incorrect password.')
        studio.get_by_label('Studio password').fill('test-studio')
        studio.get_by_role('button', name='Sign in').click()
        expect(studio.get_by_role('heading', name='New product')).to_be_visible()

        def fill(sku, name, stock):
            studio.get_by_label('Product name').fill(name)
            studio.get_by_label('SKU').fill(sku)
            studio.get_by_label('Category').select_option('Décor')
            studio.get_by_label('Description').fill('A handcrafted piece for the collection.')
            studio.get_by_label('Price (₹)').fill('2200')
            studio.get_by_label('Stock').fill(str(stock))

        fill('studio-vase', 'Studio Vase', 3)
        studio.get_by_role('button', name='Publish product').click()
        expect(studio.get_by_role('alert')).to_have_text('Choose one product image source.')
        studio.get_by_label('Image file').set_input_files({'name': 'fake.jpg', 'mimeType': 'image/jpeg', 'buffer': b'invalid'})
        studio.get_by_role('button', name='Publish product').click()
        expect(studio.get_by_role('alert')).to_have_text('Choose a valid JPEG, PNG or WebP image.')
        studio.get_by_label('Image file').set_input_files(STOREFRONT/'public/images/vase.jpg')
        studio.get_by_role('button', name='Publish product').click()
        expect(studio.get_by_role('status')).to_have_text('Studio Vase is live in the storefront.')

        fill('studio-url', 'Studio URL Vase', 0)
        studio.get_by_label('Image URL').fill(STORE+'/images/vase.jpg')
        studio.get_by_role('button', name='Publish product').click()
        expect(studio.get_by_role('status')).to_have_text('Studio URL Vase is live in the storefront.')
        fill('studio-url', 'Duplicate', 2)
        studio.get_by_label('Image URL').fill(STORE+'/images/vase.jpg')
        studio.get_by_role('button', name='Publish product').click()
        expect(studio.get_by_role('alert')).to_have_text('This SKU already exists.')
        studio.get_by_role('button', name='Sign out').click()
        expect(studio.get_by_label('Studio password')).to_be_visible()
        assert studio.request.post(STUDIO+'/products', form={}).status == 403

        phone = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
        phone.goto(STORE)
        expect(phone.locator('.product')).to_have_count(8)
        assert phone.evaluate('document.documentElement.scrollWidth === window.innerWidth')
        phone.get_by_label('Search products').fill('Studio Vase')
        phone.get_by_role('button', name='View Studio Vase', exact=True).click()
        image = phone.get_by_role('dialog').get_by_role('img', name='Studio Vase')
        expect(image).to_have_attribute('src', re.compile(r'^/media/'))
        assert image.evaluate('img => img.decode().then(() => img.naturalWidth > 0)')
        phone.get_by_role('button', name='Add to bag', exact=True).click()
        expect(phone.get_by_role('status')).to_contain_text('added to your bag')
        phone.get_by_role('button', name='Close').click()
        phone.get_by_label('Search products').fill('Studio URL Vase')
        expect(phone.get_by_text('Sold out')).to_be_visible()
        phone.get_by_role('button', name='Bag, 1 item').click()
        expect(phone.get_by_role('heading', name='Your bag')).to_be_visible()
        assert request(STORE + request(CATALOG+'/api/products/studio-vase')['image']).startswith(b'\xff\xd8')
        print('PASS uploader login/logout and CSRF, file/URL publishing, invalid image, duplicate SKU, mobile upload-to-bag and sold-out display')
        excel_tests(studio, browser)
        browser.close()


def excel_tests(studio, browser):
    endpoint = CATALOG + '/api/products/import'
    viewer = browser.new_page()
    viewer.goto(STORE)
    expect(viewer.locator('.product')).to_have_count(8)
    assert studio.request.get(STUDIO+'/products/template').status == 403
    assert studio.request.post(STUDIO+'/products/import', form={}).status == 403
    studio.get_by_label('Studio password').fill('test-studio')
    studio.get_by_role('button', name='Sign in').click()
    with studio.expect_download() as download:
        studio.get_by_role('link', name='Download the Excel template').click()
    template = load_workbook(BytesIO(download.value.path().read_bytes()))
    headers = tuple(cell.value for cell in template['Products'][1])
    assert headers == ('sku', 'name', 'category', 'description', 'price', 'stock', 'image_url')
    template.close()
    assert studio.request.post(STUDIO+'/products/import', form={}).status == 400

    def upload(*rows):
        book = Workbook()
        sheet = book.active
        sheet.title = 'Products'
        sheet.append(headers)
        for row in rows:
            sheet.append(row)
        data = BytesIO()
        book.save(data)
        book.close()
        studio.get_by_label('Excel workbook').set_input_files({
            'name': 'products.xlsx',
            'mimeType': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            'buffer': data.getvalue(),
        })
        studio.get_by_role('button', name='Import workbook').click()

    new = ('excel-chair', 'Excel Accent Chair', 'Living room', 'An imported chair.', 4900, 4, None)
    vase = request(CATALOG+'/api/products/studio-vase')
    upload(new, ('excel-bad', 'Bad price', 'Décor', 'Invalid row.', '=1+1', 1, None))
    expect(studio.get_by_role('alert')).to_contain_text('Row 3: Use plain values')
    request(CATALOG+'/api/products/excel-chair', status=404)
    upload(new, new)
    expect(studio.get_by_role('alert')).to_contain_text('Row 3: This SKU appears more than once.')
    request(CATALOG+'/api/products/excel-chair', status=404)

    upload(new, ('studio-vase', 'Updated Studio Vase', 'Décor', 'Updated from Excel.', 2500, 3, None))
    expect(studio.get_by_role('status')).to_have_text('Excel import complete. 1 added, 1 updated.')
    assert request(CATALOG+'/api/products/studio-vase')['image'] == vase['image']
    assert request(CATALOG+'/api/products/excel-chair')['image'] == '/images/placeholder.svg'
    viewer.bring_to_front()
    expect(viewer.get_by_role('button', name='Excel Accent Chair', exact=True)).to_be_visible(timeout=20000)
    updated = viewer.locator('.product').filter(has_text='Updated Studio Vase')
    expect(updated).to_contain_text('₹2,500')
    viewer.get_by_role('button', name='Add Excel Accent Chair to bag').click()
    expect(viewer.get_by_role('button', name='Bag, 1 item')).to_be_visible()
    viewer.get_by_role('button', name='Bag, 1 item').click()
    expect(viewer.get_by_role('dialog')).to_contain_text('₹4,900')
    request(endpoint, 'POST', [vase], 403)
    failed_products = [{**vase, 'id': 'sql-rollback'}, {**vase, 'price': -1}]
    request(endpoint, 'POST', failed_products, 400, **{'X-Write-Key': 'test-upload'})
    request(CATALOG+'/api/products/sql-rollback', status=404)
    assert request(CATALOG+'/api/products/studio-vase')['price'] == 2500
    print('PASS Excel template, protected import, row errors, duplicate detection, atomic rollback, SKU upsert, photo preservation, visible storefront sync and add-to-bag')


def service_tests(stack):
    sku = 'studio-vase'
    stock = lambda: request(CATALOG+'/api/products/'+sku)['stock']
    new_cart = lambda: CART + '/api/carts/' + str(uuid4())
    put = lambda url, item, quantity, status=200: request(url+'/items/'+item, 'PUT', {'quantity': quantity}, status)
    order_url = lambda url: ORDERS + '/api/orders/' + url.rsplit('/', 1)[1]
    buy = lambda url, revision, status=200: request(order_url(url), 'POST', {'revision': revision, 'customer': CUSTOMER}, status)

    a, b, rollback = new_cart(), new_cart(), new_cart()
    assert request(a)['items'] == {}
    put(a, 'unknown', 1, 404)
    put(a, sku, -1, 400)
    put(a, sku, 4, 409)
    product = request(CATALOG+'/api/products/'+sku)
    request(CATALOG+'/api/products', 'POST', product, 403)
    request(CATALOG+'/api/products', 'POST', {**product, 'price': -1}, 400, **{'X-Write-Key': 'test-upload'})
    request(CATALOG+'/internal/reservations/'+str(uuid4()), 'POST', {'items': {sku: 1}}, 403)
    request(CART+'/internal/carts/'+a.rsplit('/', 1)[1]+'/'+str(uuid4()), 'DELETE', status=403)
    assert stock() == 3
    put(a, 'halo-lamp', 1)
    rev_a = put(a, sku, 3)['revision']
    rev_b = put(b, sku, 3)['revision']
    put(rollback, 'halo-lamp', 1)
    rev_rollback = put(rollback, sku, 1)['revision']
    lamp_stock = request(CATALOG+'/api/products/halo-lamp')['stock']
    request(order_url(b), 'POST', {'revision': rev_b, 'customer': {**CUSTOMER, 'email': 'invalid'}}, 400)
    with ThreadPoolExecutor() as pool:
        results = list(pool.map(lambda item: settle(item, order_url), [(a, rev_a), (b, rev_b)]))
    assert sorted(code for code, _ in results) == [200, 409]
    assert stock() == 0
    a_won = results[0][0] == 200
    won, rev, lost = (a, rev_a, b) if a_won else (b, rev_b, a)
    buy(rollback, rev_rollback, 409)
    assert request(CATALOG+'/api/products/halo-lamp')['stock'] == lamp_stock - int(a_won)
    assert request(order_url(rollback)) == []
    assert request(won)['items'] == {}
    assert request(lost)['items']
    same = buy(won, rev)
    assert same['total'] == 7500 + (3499 if a_won else 0)
    assert same['id'] == rev and len(request(order_url(won))) == 1
    assert not request(order_url(new_cart()))
    buy(new_cart(), rev, 404)
    assert stock() == 0
    print('PASS backend validation, private write routes, atomic stock reservation, oversell race and checkout replay')

    retry_cart = new_cart()
    initial = put(retry_cart, 'forma-chair', 1)['revision']
    resume = put(retry_cart, 'forma-chair', 2)['revision']
    buy(retry_cart, initial, 409)
    stack.stop('catalog')
    buy(retry_cart, resume, 503)
    stack.stop('cart')
    stack.start('catalog')
    ready(CATALOG+'/api/products')
    assert stock() == 0
    buy(retry_cart, resume, 503)
    assert request(order_url(retry_cart))[0]['id'] == resume
    assert request(CATALOG+'/api/products/forma-chair')['stock'] == 13
    stack.start('cart')
    ready(retry_cart)
    assert buy(retry_cart, resume)['total'] == 25998
    assert request(retry_cart)['items'] == {}
    assert request(CATALOG+'/api/products/forma-chair')['stock'] == 13

    saved_cart = new_cart()
    put(saved_cart, 'linen-cushion', 1)
    stack.stop('cart')
    stack.stop('orders')
    stack.stop('uploader')
    for app in ('cart', 'orders', 'uploader'):
        stack.start(app)
    ready(saved_cart)
    ready(order_url(retry_cart))
    ready(STUDIO)
    assert request(saved_cart)['items'] == {'linen-cushion': 1}
    assert request(order_url(retry_cart))[0]['id'] == resume
    assert request(STORE + request(CATALOG+'/api/products/studio-vase')['image']).startswith(b'\xff\xd8')
    print('PASS stale-cart rejection, checkout retry after catalog and cart outages and persistence across service restarts')


def settle(item, order_url):
    url, revision = item
    try:
        return 200, request(order_url(url), 'POST', {'revision': revision, 'customer': CUSTOMER})
    except AssertionError as error:
        if 'got 409' not in str(error):
            raise
        return 409, str(error)


if __name__ == '__main__':
    with TemporaryDirectory(prefix='loom-e2e-') as data, running(data) as stack:
        browser_tests()
        service_tests(stack)
    print('All end-to-end checks passed.')
