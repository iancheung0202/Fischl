from commands.CoOp.coOpSystem import VIEWS as CO_OP_VIEWS
from commands.Custom.celestial import LeaksAccessCelestial, RefreshStaffViewCelestial
from commands.Custom.levelUp import ShowPerksBulletin
from commands.Events.chests import PersistentChestInfoView
from commands.Events.games.double import UserSelectView
from commands.Events.helperFunctions import RetiredButtons, TierRewardsView
from commands.Partnership.partnershipSystem import PartnerRequestButtonView
from commands.Utility.topic import TopicAcceptRejectView
from shared.Tickets.tickets import (
    CloseTicketButton,
    ConfirmCloseTicketButtons,
    CreateTicketButtonView,
    SelectView,
    TicketAdminButtons,
)

views = [
    *CO_OP_VIEWS,
    LeaksAccessCelestial,
    RefreshStaffViewCelestial,
    UserSelectView,
    ShowPerksBulletin,
    PartnerRequestButtonView,
    PersistentChestInfoView,
    TierRewardsView,
    RetiredButtons,
    CloseTicketButton,
    TicketAdminButtons,
    ConfirmCloseTicketButtons,
    CreateTicketButtonView,
    SelectView,
    TopicAcceptRejectView,
]
