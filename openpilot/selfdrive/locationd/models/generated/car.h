#pragma once
#include "rednose/helpers/ekf.h"
extern "C" {
void car_update_25(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_24(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_30(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_26(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_27(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_29(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_28(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_31(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_err_fun(double *nom_x, double *delta_x, double *out_8718746424803814306);
void car_inv_err_fun(double *nom_x, double *true_x, double *out_6515169291911141049);
void car_H_mod_fun(double *state, double *out_5539781171929852895);
void car_f_fun(double *state, double dt, double *out_524661174164385214);
void car_F_fun(double *state, double dt, double *out_84855533347605671);
void car_h_25(double *state, double *unused, double *out_528702104406434658);
void car_H_25(double *state, double *unused, double *out_744950329001983786);
void car_h_24(double *state, double *unused, double *out_5852717490666193280);
void car_H_24(double *state, double *unused, double *out_1427699270003515780);
void car_h_30(double *state, double *unused, double *out_4316539175706955731);
void car_H_30(double *state, double *unused, double *out_3263283287509232413);
void car_h_26(double *state, double *unused, double *out_5074389320867774541);
void car_H_26(double *state, double *unused, double *out_2996552989872072438);
void car_h_27(double *state, double *unused, double *out_8897498556862640516);
void car_H_27(double *state, double *unused, double *out_1088519975708807502);
void car_h_29(double *state, double *unused, double *out_5260049028608618166);
void car_H_29(double *state, double *unused, double *out_3773514631823624597);
void car_h_28(double *state, double *unused, double *out_2114102082418210287);
void car_H_28(double *state, double *unused, double *out_1308884385245905977);
void car_h_31(double *state, double *unused, double *out_6438613060274597836);
void car_H_31(double *state, double *unused, double *out_3622761092105423914);
void car_predict(double *in_x, double *in_P, double *in_Q, double dt);
void car_set_rotational_inertia(double x);
void car_set_center_to_front(double x);
void car_set_center_to_rear(double x);
void car_set_stiffness_front(double x);
void car_set_stiffness_rear(double x);
}