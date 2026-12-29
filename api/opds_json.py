import datetime
import logging
import json

import pytz

from django.urls import reverse
from urllib.parse import quote as urlquote

from regluit.core import models, facets
import regluit.core.cc as cc

from .opds import (
    add_query_component,
    has_search_facet,
)

logger = logging.getLogger(__name__)

licenses = cc.LICENSE_LIST

FORMAT_TO_MIMETYPE = {'pdf':"application/pdf",
                      'epub':"application/epub+zip",
                      'mobi':"application/x-mobipocket-ebook",
                      'html':"text/html",
                      'text':"text/html"}

UNGLUEIT_URL = 'https://unglue.it'
ACQUISITION = "application/opds+json"
FACET_RELATION = "opds:facet"
JSONCONTEXT = "http://opds-spec.org/opds.jsonld"

def feeds():
    for facet_path in facets.get_all_facets('Format'):
        yield get_facet_facet(facet_path)
    for facet_path in facets.get_all_facets('Keyword'):
        yield get_facet_facet(facet_path)

def get_facet_class(name):
    return get_facet_facet(name)

def text_node(tag, text):
    return {tag:text}

def html_node(tag, html):
    return {tag:html}

def isbn_node(isbn):
    return  'urn:ISBN:'+ isbn

def work_node(work, facet=None):
    metadata = {
        "@type": "http://schema.org/EBook",
        "id": "{base}{url}".format(
            base=UNGLUEIT_URL,
            url=reverse('work_identifier', kwargs={'work_id':work.id})
        )
    }
    links = []
    images = []
    acquires = []
    content = {
        "metadata": metadata,
        "links": links,
        "images": images,
        "acquire": acquires
    }
    # title
    metadata["title"] = work.title

    # id
    links.append({
        "rel": "self",
        "href": "{base}{url}?work={id}".format(
            base=UNGLUEIT_URL,
            url=reverse('opdsjson_acqusition', args=['all']),
            id=work.id
        ),
        "type": "application/opds-publication+json"
    })

    updated = None

    # links for all ebooks
    ebooks = facet.filter_model("Ebook", work.ebooks()) if facet else work.ebooks()
    versions = set()

    for ebook in ebooks:
        if updated is None:
            # most recent ebook, first ebook in loop
            updated = ebook.created.isoformat()
        metadata['updated'] = updated
        if not ebook.version_label in versions:
            versions.add(ebook.version_label)
            # ebook.download_url is an absolute URL with the protocol, domain, and path baked in
            acquire = {
                "rel": "opds:acquisition:open-access",
                "href": add_query_component(ebook.download_url, "feed=opds"),
                "rights": str(ebook.rights)
            }
            if ebook.is_direct():
                acquire["type"] = FORMAT_TO_MIMETYPE.get(ebook.format, "")
            else:
                # indirect acquisition, i.e. google books
                acquire["type"] = "text/html"
                acquire["indirectAcquisition"] = {
                    "type": FORMAT_TO_MIMETYPE.get(ebook.format)
                }
            if ebook.version_label:
                acquire["version"] = ebook.version_label

            acquires.append(acquire)

    # get the cover -- assume jpg?
    if work.cover_image_small():
        cover_node = {
            "href": work.cover_image_small(),
            "type": "image/"+work.cover_filetype(),
        }
        images.append(cover_node)
    if work.cover_image_thumbnail():
        cover_node2 = {
            "href": work.cover_image_thumbnail(),
            "type": "image/"+work.cover_filetype(),
        }
        images.append(cover_node2)


    # <dcterms:issued>2012</dcterms:issued>
    metadata["issued"] = work.publication_date

    # author
    # TO DO: include all authors?
    metadata["author"] = work.author()

    # publisher
    #<dcterms:publisher>Open Book Publishers</dcterms:publisher>
    if work.publishers().exists():
        metadata["publishers"] = [
            {"publisher": publisher.name.name} for publisher in work.publishers()
        ]
    # language
    metadata["language"] = work.language

    # description
    metadata["summary"] = work.description

    # identifiers
    if work.identifiers.filter(type='isbn'):
        metadata['identifiers'] = [
            isbn_node(isbn.value) for isbn in work.identifiers.filter(type='isbn')[0:9]
        ]  # 10 should be more than enough

    # subject tags
    subjects = [subject.name for subject in work.subjects.all()]
    if subjects:
        metadata["subjects"] = subjects

    # age level
    # <category term="15-18" scheme="http://schema.org/typicalAgeRange"
    # label="Teen - Grade 10-12, Age 15-18"/>
    if work.age_level:
        age_level_node_attrib = {}
        age_level_node = {"category": age_level_node_attrib}
        age_level_node_attrib["scheme"] = 'http://schema.org/typicalAgeRange'
        age_level_node_attrib["term"] = work.age_level
        age_level_node_attrib["label"] = work.get_age_level_display()
        metadata.update(age_level_node)


    # rating
    metadata["rating"] = {"ratingValue":"{:}".format(work.priority())}
    return content

class Facet:
    title = ''
    works = models.Work.objects.none()
    feed_path = ''
    description = ''

    def feed(self, page=None, order_by='newest'):
        if has_search_facet(getattr(self, 'facet_object', None)):
            ordering = facets.get_search_order_by(order_by)
        else:
            ordering = facets.get_order_by(order_by)
        self.works = self.works.order_by(*ordering)
        return opds_feed_for_works(self, page=page, order_by=order_by)

    def updated(self):
        # return the creation date for most recently added item
        key = f"{self.feed_path.replace(' ', '_')}_updated"
        if not self.works.exists():
            return pytz.utc.localize(datetime.datetime.utcnow()).isoformat()
        value = cache.get(key)
        if value is None:
            value = pytz.utc.localize(self.works.latest('created').created).isoformat()
            cache.set(key, value, 100000)
        return value

def get_facet_facet(facet_path):
    class Facet_Facet(Facet):

        def __init__(self, facet_path=facet_path):
            self.feed_path = facet_path
            self.facet_object = facets.get_facet_object(facet_path)
            self.title = "Unglue.it"
            for facet in self.facet_object.facets():
                self.title = self.title + " " + facet.title
            self.works = self.facet_object.get_query_set()
            self.description = self.facet_object.description
    return Facet_Facet

def opds_feed_for_work(work_id):
    class single_work_facet:
        def __init__(self, work_id):
            class NullFacet(facets.BaseFacet):
                def get_other_groups(self):
                    return[]
            try:
                works = models.Work.objects.filter(id=work_id)
            except models.Work.DoesNotExist:
                works = models.Work.objects.none()
            except ValueError:
                # not a valid work_id
                works = models.Work.objects.none()
            self.works = works
            self.title = 'Unglue.it work #%s' % work_id
            self.feed_path = ''
            self.facet_object = NullFacet(None)
    return opds_feed_for_works(single_work_facet(work_id))

def opds_feed_for_works(the_facet, page=None, order_by='newest'):
    if order_by == 'none':
        books_per_page = 50000
        order_by = 'newest'
    else:
        books_per_page = 50
    works = the_facet.works.distinct()
    feed_path = the_facet.feed_path
    title = the_facet.title
    metadata = {"title": title}
    links = []

    # add title
    # TO DO: will need to calculate the number items and where in the feed we are

    metadata['title'] = title + ' - sorted by ' + order_by

    # links:  start, self, next/prev (depending what's necessary -- to start with put all CC books)

    if not page:
        page = 0
    else:
        try:
            page = int(page)
        except TypeError:
            page = 0

    # self link
    append_navlink(links, 'self', feed_path, page, order_by,
                   title="First {}".format(books_per_page))

    # next link
    # SQL-side slice (LIMIT/OFFSET), not islice, and one extra work instead of
    # a second query — see api/opds.py / #1189, #1265.
    works = list(works[books_per_page * page:books_per_page * page + books_per_page + 1])
    if len(works) > books_per_page:
        append_navlink(links, 'next', feed_path, page+1, order_by,
                       title="Next {}".format(books_per_page))

    # sort facets
    append_navlink(links, FACET_RELATION, feed_path, None, 'popular', group="Order",
                   active=order_by == 'popular', title="Sorted by popularity")
    append_navlink(links, FACET_RELATION, feed_path, None, 'newest', group="Order",
                   active=order_by == 'newest', title="Sorted by newest")

    #other facets (not on search feeds; see api/opds.py and #1265)
    if not has_search_facet(the_facet.facet_object):
        for other_group in the_facet.facet_object.get_other_groups():
            for facet_object in other_group.get_facets():
                append_navlink(
                    links, FACET_RELATION,
                    feed_path + '/' + facet_object.facet_name, None, order_by,
                    group=other_group.title, title=facet_object.title
                )

    if page > 0:
        append_navlink(links, 'previous', feed_path, page-1, order_by,
                       title="Previous {}".format(books_per_page))

    yield '{' + f"""
"@context": {JSONCONTEXT},
"metadata": {json.dumps(metadata, indent=2,)},
"links": {json.dumps(links, indent=2,)},
"publications":
[
"""

    for work in works[:books_per_page]:
        node = work_node(work, facet=the_facet.facet_object)
        yield json.dumps(node, indent=2) + ',\r'
    yield '\r]\r}'

def append_navlink(links, rel, path, page, order_by, group=None, active=None, title=""):
    link = {
        "rel": rel,
        "href": UNGLUEIT_URL + "/api/opdsjson/" + urlquote(path) +
                '/?order_by=' + order_by + '&page=' + str(page),
        "type": ACQUISITION,
        "title": title,
    }
    if rel == FACET_RELATION:
        if group:
            link['facetGroup'] = group
            if active:
                link['activeFacet'] = 'true'
    links.append(link)
