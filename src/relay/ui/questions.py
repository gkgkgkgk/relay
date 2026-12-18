"""An optional chat reply above the draft, separate from live terminal controls."""
from gi.repository import Gtk, Pango

from relay.ui.widgets import box, button


class ReplyCard(Gtk.ScrolledWindow):
    def __init__(self,send,dismiss):
        super().__init__(visible=False,propagate_natural_height=True,max_content_height=320,
                         hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.request = None
        self.send,self.dismiss = send,dismiss

    def show_request(self,request):
        if request==self.request:
            return
        self.request = request
        self.set_visible(bool(request))
        if not request:
            self.set_child(None)
            return
        card = box(True,spacing=6)
        card.add_css_class('approval')
        card.add_css_class('full')
        card.add_css_class('neutral')
        self.set_child(card)
        answers = []
        submit = button('Send answer' if len(request.questions)==1 else 'Send answers',
                        lambda:self.send(request,tuple(answers)),style='choice')
        submit.add_css_class('approve')
        submit.set_sensitive(False)
        def answer(i,value):
            answers[i] = value
            submit.set_sensitive(all(answers))
        def section(i,title,options):
            answers.append('')
            head = box(spacing=6)
            text = Gtk.Label(label=title,hexpand=True,xalign=0,wrap=True,wrap_mode=Pango.WrapMode.WORD_CHAR)
            text.add_css_class('approval-question')
            head.append(text)
            if i==0:
                head.append(button('Dismiss',lambda:self.dismiss(request)))
            card.append(head)
            entry = Gtk.Entry(placeholder_text='Or type your own answer' if options else 'Type your answer',
                              max_length=2000)
            buttons = []
            def choose(selected,value):
                if selected.get_active():
                    entry.set_text('')
                    answer(i,value)
                elif not any(b.get_active() for b in buttons):
                    answer(i,'')
                for b in buttons:
                    (b.add_css_class if b.get_active() else b.remove_css_class)('selected')
            for value in options:
                b = Gtk.ToggleButton()
                b.add_css_class('choice')
                b.set_child(Gtk.Label(label=value,xalign=0,wrap=True,wrap_mode=Pango.WrapMode.WORD_CHAR))
                if buttons:
                    b.set_group(buttons[0])
                b.connect('toggled',choose,value)
                buttons.append(b)
                card.append(b)
            def typed(*_):
                if entry.get_text():
                    for b in buttons:
                        b.set_active(False)
                answer(i,entry.get_text().strip())
            entry.connect('changed',typed)
            entry.connect('activate',lambda *_: submit.emit('clicked') if submit.get_sensitive() else None)
            card.append(entry)
        for i,(title,options) in enumerate(request.questions):
            section(i,title,options)
        card.append(submit)
        self.get_vadjustment().set_value(0)
