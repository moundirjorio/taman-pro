"""Inspect public Commons file pages without database access or credentials."""
import json
import sys
from urllib.parse import quote
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup


def inspect(title):
    url = 'https://commons.wikimedia.org/wiki/' + quote('File:' + title.replace(' ', '_'), safe=':')
    request = Request(url, headers={'User-Agent': 'TamanProVehicleCatalogue/1.0'})
    with urlopen(request, timeout=25) as response:
        soup = BeautifulSoup(response.read(), 'html.parser')
    original = soup.select_one('.fullImageLink a')
    author_label = soup.find(id='fileinfotpl_aut')
    author = author_label.find_next_sibling('td').get_text(' ', strip=True) if author_label else ''
    licenses = sorted(set(a.get('href') for a in soup.select('a[href]')
                          if 'creativecommons.org/licenses/' in a.get('href', '')
                          or 'creativecommons.org/publicdomain/' in a.get('href', '')))
    return {'title': title, 'source': url, 'original': original.get('href') if original else None,
            'author': author, 'licenses': licenses}


if __name__ == '__main__':
    print(json.dumps(inspect(sys.argv[1]), ensure_ascii=True))
